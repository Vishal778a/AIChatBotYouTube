# 🤖 YouTube Livestream Multilingual Chatbot

A real-time chatbot for YouTube livestreams using OpenAI and Google APIs. It listens to chat messages during a stream and responds intelligently in **English**, **Hindi**, or **Hinglish**, using OpenAI GPT.

---

## ✨ Features

- Responds to YouTube live chat in real-time
- Detects and replies in the user's language (English, Hindi, Hinglish)
- Uses OpenAI's streaming API for fast, smart replies
- Skips old messages and avoids replying to itself
- Flask health-check server to keep bot alive on cloud platforms
- Message splitting (under 200 characters per part) for YouTube limits

---

## 🧩 Requirements

- Python 3.8+
- OpenAI API key
- Google Cloud Project with YouTube Data API v3 enabled
- OAuth 2.0 credentials for YouTube (token.json)

---

## 🔧 Setup Instructions

### 1. Clone the Repository

```bash
git clone https://github.com/Vishal778a/AIChatBotYouTube.git
cd youtube-livestream-chatbot
Flask
openai
google-api-python-client
google-auth
google-auth-oauthlib


pip install -r requirements.txt
