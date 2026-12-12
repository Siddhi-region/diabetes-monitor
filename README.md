# CareLoop - Caregiver Glucose Monitor (prototype)

Simulated data only. Alerts are prompts for caregiver review, not a diagnosis.

## Run on your computer (Windows)
1. Open this folder in File Explorer, click the address bar, type `powershell`, press Enter.
2. Run:
       py -m pip install -r requirements.txt
       py -m streamlit run app.py
3. The app opens at http://localhost:8501

## Deploy (Streamlit Community Cloud)
Upload this folder's contents to a public GitHub repo (app.py, requirements.txt, data/, .streamlit/),
then on share.streamlit.io choose the repo, branch `main`, main file `app.py`.
