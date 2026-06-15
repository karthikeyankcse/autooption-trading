# AutoOption — Automated NIFTY Options Trading System

A fully automated NIFTY options trading system for Indian markets (NSE), deployed on Oracle Cloud with Telegram bot control. Built with Python, Upstox API, and LLM-based market analysis.

> ⚠️ **Disclaimer:** This is for educational purposes only. Options trading involves significant financial risk. Past performance does not guarantee future results. Use at your own risk.

---

## 🚀 Features

- **Fully automated scanning** — NIFTY options scanner runs 9:15 AM – 3:30 PM IST
- **Three trading modes** — ORB (9:15–10:15), Fast EMA (10:15–11:00), Normal EMA (11:00+)
- **ATR-based dynamic SL/Target** — 1:2 risk-reward, SL 1× option ATR (floored 8%, capped 20%), target 2× ATR (floored 15%, capped 40%)
- **Spot slope filter** — Linear regression over last 10 candles gates CE/PE entries
- **RSI oversold guard** — PE entries require spot and last candle below VWAP when RSI < 35
- **Contract recommendation engine** — Scores contracts by bias alignment, ATM distance, DTE, OI liquidity, premium range, and VIX
- **Telegram bot control** — Full remote control via commands
- **Dual Telegram recipients** — Alerts sent to two configured accounts
- **Oracle Cloud deployment** — Runs 24/7 via systemd service
- **Cooldown timer** — Prevents rapid re-entry after stop-loss

---

## 🤖 Telegram Bot Commands

| Command | Description |
|---|---|
| `/restart` | Start the scanner (runs 9:15 AM – 3:30 PM IST) |
| `/stop` | Stop the scanner |
| `/status` | Check current scanner status |
| `/settoken <token>` | Update Upstox access token live |
| `/setfile` | Upload a new `.py` file to update the script remotely |
| `/help` | Show all available commands |

---

## ⚙️ Configuration

Edit the `CONFIG` block at the top of the script:

```python
CONFIG = {
    "api_key"           : "YOUR_UPSTOX_API_KEY",
    "api_secret"        : "YOUR_UPSTOX_API_SECRET",
    "access_token"      : os.environ.get("UPSTOX_ACCESS_TOKEN", ""),
    "telegram_token"    : "YOUR_TELEGRAM_BOT_TOKEN",
    "telegram_chat_id"  : "YOUR_TELEGRAM_CHAT_ID",
    "telegram_token_2"  : "YOUR_TELEGRAM_BOT_TOKEN_2",    # optional second recipient
    "telegram_chat_id_2": "YOUR_TELEGRAM_CHAT_ID_2",
}
```

---

## 🛠️ Tech Stack

- **Language:** Python 3.10+
- **Market Data:** Upstox API v3 (historical candles, market quotes, OI)
- **Order Execution:** Zerodha Kite API (MIS product type, intraday only)
- **Cloud:** Oracle Cloud Always Free VM (Ubuntu)
- **Process Management:** systemd service
- **Remote Control:** Telegram Bot API
- **Analysis:** Linear regression, ATR, RSI, VWAP, EMA

---

## ☁️ Oracle Cloud Deployment

### Setup systemd service

```bash
sudo nano /etc/systemd/system/autooption.service
```

```ini
[Unit]
Description=AutoOption Trading Bot
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu
ExecStart=/usr/bin/python3 /home/ubuntu/AutoOptionFinalCloud.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable autooption
sudo systemctl start autooption
```

### Daily workflow

```bash
# 1. Get fresh Upstox token from https://account.upstox.com
# 2. Send via Telegram: /settoken <your_new_token>
# 3. Send: /restart
# Scanner runs automatically until 3:30 PM IST
```

---

## 📋 Requirements

```
python-telegram-bot
requests
numpy
scipy
```

```bash
pip install requests numpy scipy
```

---

## 🔐 Security Notes

- Never commit real API keys — use environment variables or `token.env` file
- Whitelist your Oracle Cloud static IP at Upstox developer console: `account.upstox.com/developer/apps`
- `token.env` file is gitignored — never push it

---

## 📊 Trading Parameters

| Parameter | Value |
|---|---|
| Capital | ₹25,000 |
| Lot size | 1 lot |
| Max risk per trade | ₹500 |
| Style | Intraday only (MIS) |
| Instrument | NIFTY options (NSE) |

---

## 👤 Author

**Karthikeyan K** — EDA Automation Engineer & Python Developer  
[github.com/karthikeyankcse](https://github.com/karthikeyankcse)
