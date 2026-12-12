import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# ---------- Page setup ----------
st.set_page_config(
    page_title="CareLoop - Caregiver Glucose Monitor",
    page_icon="🩺",
    layout="wide",
)

DATA = Path(__file__).parent / "data"

SCENARIOS = {
    1: "Day 1 - Normal day with logged meals",
    2: "Day 2 - Alert example (night low + unlogged snack)",
    3: "Day 3 - Noisy and missing data",
}

SEVERITY = {"urgent_review": 3, "review_low": 2, "rapid_fall": 2,
            "review_high": 1, "rapid_rise_unlogged": 1, "above_baseline": 1,
            "data_unavailable": 0}

KIND_LABELS = {
    "urgent_review": "Urgent low",
    "review_low": "Low glucose",
    "rapid_fall": "Falling fast",
    "review_high": "High glucose",
    "rapid_rise_unlogged": "Rapid rise (no meal logged)",
    "above_baseline": "Above the usual level",
    "data_unavailable": "Data unavailable",
}

NEXT_STEPS = ["Checked on the patient", "Contacted the care team (simulated)",
              "Will re-check in 15 minutes", "Following the agreed care plan"]

DISCLAIMER = ("This is not a medical diagnosis. If you feel unwell, follow your agreed "
              "care plan or contact your care team.")

# ---------- Load the files exported by the notebook ----------
@st.cache_data
def load_data():
    readings = pd.read_csv(DATA / "readings.csv", parse_dates=["timestamp"])
    meals = pd.read_csv(DATA / "meals.csv", parse_dates=["timestamp"])
    queue = pd.read_csv(
        DATA / "alert_queue.csv",
        parse_dates=["created_at", "end", "acknowledged_at", "reminder_at", "escalated_at"],
    )
    audit = pd.read_csv(DATA / "audit_log.csv", parse_dates=["time"])
    comparison = pd.read_csv(DATA / "detector_comparison.csv")
    meta = json.loads((DATA / "meta.json").read_text(encoding="utf-8"))
    return readings, meals, queue, audit, comparison, meta


readings, meals, queue, audit, comparison, meta = load_data()


# ---------- Styling ----------
st.markdown(
    """
    <style>
    .block-container {padding-top: 1.6rem;}
    .status-box {border-radius: 14px; padding: 16px 20px; margin: 6px 0 14px 0; border-left: 8px solid;}
    .status-title {font-size: 1.25rem; font-weight: 700; margin: 0;}
    .status-text {margin: 4px 0 0 0; font-size: 0.97rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

STATUS_STYLES = {
    "urgent":  {"bg": "#FEE2E2", "border": "#DC2626", "icon": "🔴"},
    "attention": {"bg": "#FFEDD5", "border": "#EA580C", "icon": "🟠"},
    "handled": {"bg": "#E0F2FE", "border": "#0284C7", "icon": "🔵"},
    "nodata":  {"bg": "#E5E7EB", "border": "#6B7280", "icon": "⚪"},
    "ok":      {"bg": "#DCFCE7", "border": "#16A34A", "icon": "🟢"},
}


def day_status(day_readings, day_queue):
    """Pick the one status message that best describes the selected day."""
    if (day_queue["severity"] == 3).any() and day_queue["status"].str.contains("escalated|new").any():
        return "urgent", "Urgent review prompt", "An urgent alert has not been acknowledged yet."
    if day_queue["status"].str.contains("escalated|new", na=False).any():
        return "attention", "Needs attention", "At least one alert is still waiting for acknowledgement."
    if (day_readings["dq_status"] == "data_unavailable").any():
        return "nodata", "Some data was unavailable", "We could not assess glucose during a gap in readings."
    if len(day_queue):
        return "handled", "Alerts handled", "Every alert today was acknowledged and a next step was recorded."
    return "ok", "Readings follow the usual pattern", "No alerts today. Meal-related rises are shown but not notified."


def build_chart(day_readings, day_queue, day_meals, thresholds, snack_time=None):
    """Interactive glucose chart for one day."""
    fig = go.Figure()
    t0, t1 = day_readings["timestamp"].min(), day_readings["timestamp"].max()
    low, high = thresholds["low"], thresholds["high"]

    # target band (70-180)
    fig.add_shape(type="rect", x0=t0, x1=t1, y0=low, y1=high, xref="x", yref="y",
                  fillcolor="rgba(22,163,74,0.07)", line_width=0, layer="below")

    # main glucose line (gaps stay as gaps)
    fig.add_trace(go.Scatter(
        x=day_readings["timestamp"], y=day_readings["glucose_clean"], mode="lines",
        name="Glucose", line=dict(color="#0F766E", width=2.5), connectgaps=False,
        hovertemplate="%{x|%H:%M} - %{y:.0f} mg/dL<extra></extra>"))

    # expected meal rise
    exp = day_readings[(day_readings["rule_state"] == "expected_meal_rise") |
                       (day_readings["roll_state"] == "expected_meal_rise")]
    fig.add_trace(go.Scatter(
        x=exp["timestamp"], y=exp["glucose_clean"], mode="markers", name="Expected meal rise (no alert)",
        marker=dict(color="#16A34A", size=7),
        hovertemplate="%{x|%H:%M} - %{y:.0f} mg/dL<br>Expected after a logged meal<extra></extra>"))

    # model "worth a look" (never notified)
    ml = day_readings[day_readings["ml_alert"] & day_readings["alert_kind"].isna()]
    fig.add_trace(go.Scatter(
        x=ml["timestamp"], y=ml["glucose_clean"], mode="markers", name="Model: worth a look (not notified)",
        marker=dict(color="rgba(0,0,0,0)", size=11, line=dict(color="#6B7280", width=2)),
        hovertemplate="%{x|%H:%M} - %{y:.0f} mg/dL<br>Unusual for this patient<extra></extra>"))

    # sensor errors
    bad = day_readings[day_readings["dq_status"] == "implausible"]
    fig.add_trace(go.Scatter(
        x=bad["timestamp"], y=[15] * len(bad), mode="markers", name="Sensor error (not used)",
        marker=dict(color="#111827", size=10, symbol="x"),
        hovertemplate="%{x|%H:%M} - impossible reading ignored<extra></extra>"))

    # alert bands
    for _, q in day_queue.iterrows():
        color = "220,38,38" if q["severity"] >= 2 else ("234,88,12" if q["severity"] == 1 else "107,114,128")
        fig.add_shape(type="rect", x0=q["created_at"], x1=q["end"] + pd.Timedelta(minutes=15),
                      y0=0, y1=300, xref="x", yref="y", fillcolor=f"rgba({color},0.15)", line_width=0, layer="below")
        fig.add_annotation(x=q["created_at"], y=298, text=f"<b>{q['alert_id']}</b>", showarrow=False,
                           xanchor="left", yanchor="top", font=dict(color=f"rgb({color})", size=12))

    # data unavailable
    gap = day_readings[day_readings["dq_status"] == "data_unavailable"]
    if len(gap):
        fig.add_shape(type="rect", x0=gap["timestamp"].min(), x1=gap["timestamp"].max() + pd.Timedelta(minutes=15),
                      y0=0, y1=300, xref="x", yref="y", fillcolor="rgba(107,114,128,0.30)", line_width=0, layer="below")
        fig.add_annotation(x=gap["timestamp"].min(), y=160, text="<b>DATA UNAVAILABLE</b>", showarrow=False,
                           xanchor="left", font=dict(color="#374151", size=11))

    # logged meals
    for _, m in day_meals.iterrows():
        fig.add_shape(type="line", x0=m["timestamp"], x1=m["timestamp"], y0=0, y1=290, xref="x", yref="y",
                      line=dict(color="#16A34A", width=1.5, dash="dot"))
        fig.add_annotation(x=m["timestamp"], y=268, text=f"🍽 {m['meal']}", showarrow=False,
                           xanchor="left", font=dict(color="#15803D", size=11))

    # optional simulation marker
    if snack_time is not None:
        fig.add_shape(type="line", x0=snack_time, x1=snack_time, y0=0, y1=290, xref="x", yref="y",
                      line=dict(color="#7C3AED", width=1.5, dash="dash"))
        fig.add_annotation(x=snack_time, y=245, text="Unlogged snack (simulation)", showarrow=False,
                           xanchor="left", font=dict(color="#7C3AED", size=11))

    # thresholds
    for value, label, color in [(low, f"Low limit {low}", "#DC2626"), (high, f"High limit {high}", "#EA580C")]:
        fig.add_shape(type="line", x0=t0, x1=t1, y0=value, y1=value, xref="x", yref="y",
                      line=dict(color=color, width=1, dash="dash"))
        fig.add_annotation(x=t1, y=value, text=label, showarrow=False, xanchor="right", yanchor="bottom",
                           font=dict(color=color, size=10))

    fig.update_layout(
        template="plotly_white", height=520, margin=dict(l=10, r=10, t=10, b=10),
        yaxis=dict(title="Glucose (mg/dL)", range=[0, 300]),
        xaxis=dict(title=None, tickformat="%H:%M"),
        legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0),
        hovermode="x unified",
    )
    return fig


def severity_icon(sev):
    return "🔴" if sev >= 2 else ("🟠" if sev == 1 else "⚪")


def notification_text(alert, patient_id):
    """The simulated in-app notification the caregiver receives."""
    if alert["kind"] == "data_unavailable":
        title = "Data unavailable"
        advice = "We can't assess glucose right now. Please check the sensor and the patient's usual routine."
    elif alert["severity"] == 3:
        title = "Urgent review prompt"
        advice = "Please check on the patient now and follow the agreed care plan."
    else:
        title = "Review prompt"
        advice = "Please check on the patient and follow the agreed care plan."
    return (f"{title} for {patient_id} at {alert['created_at']:%d %b %H:%M}\n\n"
            f"Why: {alert['reason']}\n\n{advice}\n\n"
            f"This is a prompt for review, not a diagnosis.")


def patient_message(row):
    """Calm, non-diagnostic message for the patient at one reading."""
    kind = row["alert_kind"]
    if row["dq_status"] in ("data_unavailable", "implausible") or kind == "data_unavailable":
        return "We are not receiving usable readings right now. Please check that your sensor is working."
    if isinstance(kind, str):
        if SEVERITY.get(kind, 0) == 3:
            return "Your latest reading needs attention. Your caregiver has been notified right away."
        return "Your recent readings are different from your usual pattern. Your caregiver has been notified to check in."
    if row["rule_state"] == "expected_meal_rise" or row["roll_state"] == "expected_meal_rise":
        return "Your reading is higher after the meal you logged. We are keeping an eye on it."
    return "Your recent readings look like your usual pattern."

# ---------- Sidebar ----------
with st.sidebar:
    st.title("🩺 CareLoop")
    st.caption("Caregiver early-warning prototype")

    st.subheader("Patient")
    st.write(f"**ID:** {meta['patient_id']}  \n**Caregiver:** {meta['caregiver_id']}")

    st.subheader("Mock consent")
    consent_on = st.toggle("Consent given (demo)", value=meta["consent"]["given"])
    st.caption("Monitored: " + ", ".join(meta["consent"]["monitored_signals"]))
    st.caption("Visible to: " + ", ".join(meta["consent"]["visible_to"]))

    st.subheader("Scenario")
    day = st.radio("Choose a day", list(SCENARIOS), format_func=lambda d: SCENARIOS[d])

    st.subheader("Demo options")
    show_sim = st.checkbox("Show simulation markers", value=True,
                           help="Marks the unlogged snack we planted. A real caregiver would not see this.")
    if st.button("Reset demo"):
        st.session_state["acks"] = {}
        st.rerun()

# ---------- Consent gate ----------
if not consent_on:
    st.error("Monitoring is paused: no consent is recorded. Turn consent back on in the sidebar.")
    st.stop()

# ---------- Header ----------
st.title("Caregiver dashboard")
st.warning(
    "**Simulated data only.** Alerts are prompts for caregiver review, not a diagnosis, "
    "and no real notifications are sent."
)

# ---------- Acknowledgements made inside the app (kept for this session only) ----------
if "acks" not in st.session_state:
    st.session_state["acks"] = {}

queue = queue.copy()
for alert_id, step in st.session_state["acks"].items():
    mask = queue["alert_id"] == alert_id
    queue.loc[mask, "status"] = "acknowledged (in app)"
    queue.loc[mask, "next_step"] = step

# ---------- Data for the selected day ----------
day_readings = readings[readings["day"] == day]
day_date = day_readings["timestamp"].dt.date.iloc[0]
day_queue = queue[queue["created_at"].dt.date == day_date]
day_meals = meals[meals["timestamp"].dt.date == day_date]

availability = (day_readings["dq_status"] == "ok").mean() * 100
open_items = day_queue[day_queue["status"].str.contains("escalated|new", na=False)]

# ---------- Tabs ----------
tab_dash, tab_alerts, tab_patient, tab_about = st.tabs(
    ["📊 Dashboard", "🔔 Alerts", "💬 Patient view", "ℹ️ How it works"]
)

with tab_dash:
    key, title, text = day_status(day_readings, day_queue)
    style = STATUS_STYLES[key]
    st.markdown(
        f"""<div class="status-box" style="background:{style['bg']}; border-color:{style['border']};">
        <p class="status-title">{style['icon']} {title}</p>
        <p class="status-text">{text}</p></div>""",
        unsafe_allow_html=True,
    )

    with st.expander("👋 New here? Quick tour", expanded=False):
        st.markdown(
            """
1. **Pick a day** in the sidebar. Day 1 is normal, Day 2 has alerts, Day 3 has missing data.
2. **Read the coloured banner.** It tells you in one line whether anything needs attention.
3. Open the **🔔 Alerts** tab to see why each alert was raised, and press **Acknowledge** to record what you did.
4. Open **💬 Patient view** to see the calm message the patient would receive.
5. Open **ℹ️ How it works** for the rules, the model comparison and the limitations.
            """
        )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Alerts today", len(day_queue), border=True)
    c2.metric("Needs attention", len(open_items), border=True)
    c3.metric("Data available", f"{availability:.0f}%", border=True)
    c4.metric("Readings", len(day_readings), border=True)

    st.subheader(SCENARIOS[day])
    snack = pd.Timestamp(meta["snack_time"]) if show_sim and pd.Timestamp(meta["snack_time"]).date() == day_date else None
    fig = build_chart(day_readings, day_queue, day_meals, meta["thresholds"], snack)
    st.plotly_chart(fig, width="stretch")

    with st.expander("How to read this chart"):
        st.markdown(
            """
- **Teal line:** glucose readings. A break in the line means no valid reading.
- **Light green band:** the demo target range (70-180 mg/dL).
- **Green dots:** a rise after a logged meal. Expected, so no notification.
- **Coloured bands (Q001, Q002...):** alerts. Red is a low, orange is a high review, grey is a data issue.
- **Grey circles:** the model found something unusual. Shown for information only, never notified.
- **Black x:** an impossible sensor reading that was ignored.
            """
        )

with tab_alerts:
    st.subheader("Alert queue")
    show_all = st.toggle("Show alerts from all days", value=False)
    shown = queue if show_all else day_queue

    if shown.empty:
        st.success("No alerts for this day. Readings follow the usual pattern.")

    for _, a in shown.iterrows():
        waiting = bool(pd.notna(a["status"]) and ("escalated" in a["status"] or a["status"] == "new"))
        with st.container(border=True):
            top_left, top_right = st.columns([3, 1])
            top_left.markdown(
                f"### {severity_icon(a['severity'])} {a['alert_id']} - {KIND_LABELS.get(a['kind'], a['kind'])}"
            )
            top_right.markdown(f"**Status:** {a['status']}")
            st.caption(f"{a['created_at']:%d %b %Y, %H:%M} to {a['end']:%H:%M}")
            st.write(f"**Why:** {a['reason']}")

            events = audit[audit["alert_id"] == a["alert_id"]].sort_values("time")
            with st.expander("Timeline"):
                for _, e in events.iterrows():
                    st.write(f"`{e['time']:%H:%M}`  {e['event']}" + (f" - {e['detail']}" if pd.notna(e["detail"]) and e["detail"] else ""))
                if a["alert_id"] in st.session_state["acks"]:
                    st.write(f"`now`  acknowledged in app - {st.session_state['acks'][a['alert_id']]}")

            with st.expander("Preview the simulated notification"):
                st.text(notification_text(a, meta["patient_id"]))

            if waiting:
                step = st.selectbox("Next step you took", NEXT_STEPS, key=f"step_{a['alert_id']}")
                if st.button("Acknowledge", key=f"ack_{a['alert_id']}", type="primary"):
                    st.session_state["acks"][a["alert_id"]] = step
                    st.rerun()
            elif pd.notna(a["next_step"]):
                st.write(f"**Next step recorded:** {a['next_step']}")

with tab_patient:
    st.subheader("What the patient sees")
    st.caption("A calm message that never names a diagnosis. Pick a time to see how it changes.")

    labels = day_readings["timestamp"].dt.strftime("%H:%M").tolist()
    chosen = st.select_slider("Time of day", options=labels, value=labels[len(labels) // 2])
    row = day_readings[day_readings["timestamp"].dt.strftime("%H:%M") == chosen].iloc[0]

    st.markdown(
        f"""<div class="status-box" style="background:#F0FDFA; border-color:#0F766E;">
        <p class="status-title">💬 {chosen}</p>
        <p class="status-text" style="font-size:1.1rem;">{patient_message(row)}</p>
        <p class="status-text" style="color:#475569;">{DISCLAIMER}</p></div>""",
        unsafe_allow_html=True,
    )

with tab_about:
    st.subheader("How CareLoop works")
    st.graphviz_chart(
        """
        digraph {
            rankdir=LR;
            node [shape=box, style="rounded,filled", fillcolor="#E7F1F0", color="#0F766E", fontname="Helvetica"];
            readings [label="Simulated glucose\\nreadings"];
            meals [label="Caregiver\\nmeal log"];
            quality [label="Data-quality\\ncheck"];
            rules [label="Meal-aware rules +\\nrolling baseline"];
            model [label="Isolation Forest\\n(secondary flag)", fillcolor="#F1F5F9"];
            queue [label="Alert queue"];
            caregiver [label="Caregiver\\ndashboard"];
            patient [label="Patient\\nmessage"];
            readings -> quality -> rules -> queue -> caregiver;
            meals -> rules;
            quality -> model -> caregiver [style=dashed];
            queue -> patient;
        }
        """
    )

    st.markdown("#### How alerts are decided")
    st.markdown(
        """
| Situation | What happens |
|---|---|
| Glucose below the urgent or low limit | Alert, always. A meal never relaxes a low. |
| Glucose above the very-high limit | Alert, always. |
| High, within 3 hours of a logged meal | Shown as an expected meal rise. No notification. |
| High, with no recent meal logged | Review prompt asking whether a meal was eaten. |
| Falling fast toward the low limit | Early review prompt. |
| Missing or impossible readings | Shown as "data unavailable". Never treated as normal. |
        """
    )

    st.markdown("#### Detector comparison (simulated data)")
    st.dataframe(
        comparison.rename(columns={
            "detector": "Detector", "events_detected": "Events detected",
            "avg_delay_min": "Avg delay (min)", "false_alert_readings": "False alert readings",
            "false_alert_episodes": "False alert episodes"}),
        width="stretch", hide_index=True,
    )
    st.caption("Days 2-3, three planted events. These are prototype checks, not clinical results.")

    st.markdown("#### Settings used (demo values)")
    st.json(meta["thresholds"])

    st.markdown("#### Limitations")
    st.markdown(
        """
- All data is **simulated**. Nothing here is validated on real patients.
- Glucose limits and the 3-hour meal window are demo values. A clinician would set real ones per patient.
- Only three events were planted, so the comparison shows the method, not real-world accuracy.
- The Isolation Forest was trained on one simulated day, so it is a secondary "worth a look" flag only.
- Notifications and escalation are simulated. No SMS, calls, or emergency contact is made.
- Acknowledgements made in the app last for the current browser session only.
        """
    )
