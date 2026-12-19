# FLAT VERSION: all files sit in one folder (easy to upload to GitHub). Main file: app.py

# Botics AI Procurement Assistant (demo)

## Run
    pip install -r requirements.txt
    streamlit run app.py

## Optional AI (email drafting + reading pasted quotes)
Windows PowerShell:
    $env:AI_PROVIDER="anthropic"; $env:ANTHROPIC_API_KEY="your-key"
Or a local model:
    $env:AI_PROVIDER="ollama"; $env:AI_MODEL="qwen2.5:7b"
Without these, the RFQ uses a fixed template and quotes come from data/sample_quotes.csv.

## Screens
Tabs 1-4: production check, RFQ draft, quote comparison and approval (sample data).
Tab 5: upload invoice/receipt PDFs -> extract, check totals and GST, detect duplicates, suggest filing name,
       then confirm to add the items to stock (an invoice can only be added once).
Tab 6: upload EasyEDA BOM CSVs -> match parts to stock items, show vendor and cost from purchase invoices,
       enter/save prices for the rest, download a costed BOM.
Tab 7: current stock, manual adjustments (opening balances) and the full ledger.
Tab 9: purchase orders with approval limits, goods receipts (stock) and invoice-to-PO matching.
CEO Home: briefing, quick commands, and one approval centre for purchase orders and payments.
Tab 10: projects, milestones, Gantt chart, progress and status, material check.
Tab 11: meeting minutes -> decisions and tasks (after you confirm); decision register.
Tab 12: compliance register (reminders only for CA-verified dates; completion needs proof) and payment commitments.
Stock, ledger and prices are saved in data/botics.db (SQLite). Delete that file to start fresh.
Uploaded files are processed in memory and not stored.

## Structure
- data/   CSV files (sample data; replace with real data)
- logic/  calculations (inventory.py) and AI helpers (ai.py), no UI code
- app/    Streamlit screens
Approval decisions are saved in data/approvals_log.csv

## Assistant and scheduler
Chat (CEO Home): with AI_PROVIDER set (see above) the assistant understands normal sentences and uses the tools. It cannot approve anything;
requests that change stock or calendars appear in the approval centre. Without AI it falls back to keyword commands.
Scheduler (runs without the dashboard open):
    python scheduler.py                       keeps running: morning briefing 07:30, end-of-day 18:30, hourly reminders and escalation
    python scheduler.py --once morning        run one job now (use with Windows Task Scheduler)
Change times with BOTICS_MORNING / BOTICS_EVENING (HH:MM). Briefings are saved in data/briefings/ and listed under Notifications.
Nothing is emailed or sent to WhatsApp yet.

## Sharing
- Same office network: double-click run_shared.bat, choose a password, send colleagues the address it shows (http://YOUR-IP:8501). Your laptop must stay on.
  Windows may ask to allow Python through the firewall; if blocked, ask IT.
- Anywhere on the internet: use a company server (Dockerfile included, ask IT) or a temporary tunnel tool approved by IT. Always set BOTICS_PASSWORD.
- Before sharing outside the office, delete data/botics.db so the copy holds no real invoices, and do not put real data in a public repository.
- The password screen is a basic shared password, not full user accounts.

## Tasks, workload, reports (added later)
Tab 8: tasks can wait for other tasks (a blocked task cannot be completed until its prerequisites are done) and carry an hours estimate.
CEO Home shows "Do this next" (the most urgent unblocked task). Tab 13: weekly management report (downloadable), workload per person, renewals and subscriptions.
Scheduler: `python scheduler.py --once weekly` writes the weekly report; while running it does so every Friday at BOTICS_WEEKLY (default 17:00).

## Team tasks (tab 14)
Assign a task to an employee with a reviewer and a deliverable. The employee acknowledges, updates progress, then submits with a deliverable.
Only the reviewer can approve (task closes) or reopen it (a note is required). Submitted tasks also appear in the CEO Home approval centre.
Follow-ups: unacknowledged after 1 day, unreviewed after 2 days, no progress news for 3 days (scheduler or app start). Every step is kept in the task history.
