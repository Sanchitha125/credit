# 💳 CreditFriends

A fun social app where friends connect, exchange credits, and dare each other to do things!

## Features
- 🔐 Register & Login
- 🔍 Search for other users
- 🤝 Send & accept connection requests
- 💼 Per-connection wallet view (see your & your friend's credits)
- 🎯 Send task/dare requests with credit bounties
- ✅ Accept / reject / complete tasks
- 🔔 Activity feed
- 📊 Profile stats

## How Credits Work
1. Every user **starts with 100 credits**
2. To make a friend do something, **send a task** and attach credits as a bounty
3. Credits are **held in escrow** until the task is completed
4. When both sides confirm the task is done, **credits transfer** to the doer
5. If a task is rejected, credits are **fully refunded**

## Run Locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Deploy on Streamlit Cloud

1. Push this folder to a GitHub repository
2. Go to https://share.streamlit.io
3. Click **New app** → select your repo → set `app.py` as the main file
4. Click **Deploy!**
