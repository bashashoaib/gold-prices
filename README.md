# GoldLive Luxe (Real App Clone)

Boss, this is a fresh rebuild from scratch.

## What this app does
- Premium luxury gold UI (Tanishq-inspired look).
- Live market board for Gold, Silver, Platinum, Copper, USDINR, Dollar Index.
- Automatic update every 1 hour.
- Stores hourly snapshots in local SQLite database (`goldlive.db`).
- Price alerts (Above/Below target).
- Gold news feed.
- Excel export report.

## Project files
```
C:\Users\shoai\OneDrive\Documents\goldlive-real-clone
  app.py
  requirements.txt
  README.md
  goldlive.db   (auto-created when app starts)
```

## Run steps (Windows)
Step 1 - Open Command Prompt

Step 2 - Go to project folder
```
cd C:\Users\shoai\OneDrive\Documents\goldlive-real-clone
```

Step 3 - Install required packages
```
python -m pip install -r requirements.txt
```

Step 4 - Start the app
```
python -m streamlit run app.py --server.port 8502
```

Step 5 - Open in browser
```
http://localhost:8502
```

## Notes
- Data source: Yahoo Finance.
- This is for analysis and planning, not official trading execution.
