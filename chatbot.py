import os
import re
import json
import time
import threading
from collections import deque
from flask import Flask
from openai import OpenAI
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from threading import Lock

# --- CONFIGURATION ---
with open("config.json") as f:
    config = json.load(f)

# OpenAI setup
openai_client = OpenAI(
    api_key=config["openai_api_key"],
    base_url=config.get("openai_base_url")
)

with open("static_responses.json", "r", encoding="utf-8") as f:
    STATIC_RESPONSES = json.load(f)
# YouTube API setup
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]

def get_static_reply(user_query):
    text = user_query.strip().lower()
    for pattern, reply in STATIC_RESPONSES.items():
        if re.search(pattern, text):
            return reply
    return None

def get_credentials():
    creds = None

    if os.path.exists("token.json"):
        try:
            creds = Credentials.from_authorized_user_file("token.json", SCOPES)

            # Always try refresh if expired and refresh_token available
            if creds and creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                    with open("token.json", "w") as token:
                        token.write(creds.to_json())
                    print("🔁 Token refreshed automatically.")
                except Exception as e:
                    print(f"⚠️ Token refresh failed: {e}")
                    creds = None  # Force re-auth below

            # If still invalid after refresh attempt
            if not creds or not creds.valid:
                creds = None

        except Exception as e:
            print(f"⚠️ Could not read token.json: {e}")
            creds = None

    # If no creds, go through OAuth flow
    if not creds:
        print("🔑 No valid token found. Launching browser for authentication...")
        try:
            flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
            creds = flow.run_local_server(port=0)
            with open("token.json", "w") as token:
                token.write(creds.to_json())
            print("✅ New token.json has been saved.")
        except Exception as e:
            print(f"❌ OAuth flow failed: {e}")
            raise

    return creds

creds = get_credentials()
youtube = build("youtube", "v3", credentials=creds)

# --- FLASK APP ---
app = Flask(__name__)

# --- CHATBOT STATE ---
messages_lock = Lock()
messages = deque(maxlen=20)
messages.append({
    "role": "system",
    "content": "You’re a witty, friendly YouTube gaming bot. Answer any question—gaming, real life, or fun—in 160 characters or less, clear, brief, and engaging."
})
processed_message_ids = set()
BOT_CHANNEL_ID = None
BLOCKED_USER_IDS = set(config.get("blocked_user_ids", []))

# --- OPENAI & YOUTUBE FUNCTIONS ---
def send_message_to_openai(user_message):
    reply = ""
    with messages_lock:
        messages.append({"role": "user", "content": user_message})
        message_history = list(messages)  # snapshot for thread safety

    try:
        stream = openai_client.chat.completions.create(
            model=config["openai_model"],
            messages=message_history,
            stream=True
        )
        for chunk in stream:
            if chunk.choices and hasattr(chunk.choices[0], "delta"):
                delta = chunk.choices[0].delta
                if delta and getattr(delta, "content", None):
                    reply += delta.content

        # Truncate reply to 160 chars max
        MAX_REPLY_LENGTH = 160
        if len(reply) > MAX_REPLY_LENGTH:
            reply = reply[:MAX_REPLY_LENGTH].rstrip() + "…"

        if reply:
            with messages_lock:
                messages.append({"role": "assistant", "content": reply})
        return reply

    except Exception as e:
        print(f"❌ Error from OpenAI: {e}")
        with messages_lock:
            if messages and messages[-1]["role"] == "user" and messages[-1]["content"] == user_message:
                messages.pop()
        return "Sorry, I encountered an error with the AI model."

def send_reply_to_youtube(live_chat_id, text):
    MAX_MSG_LENGTH = 160  # Limit chunk size to 160 characters
    chunks = [text[i:i + MAX_MSG_LENGTH] for i in range(0, len(text), MAX_MSG_LENGTH)]
    for i, chunk in enumerate(chunks):
        try:
            message_body = {
                "snippet": {
                    "type": "textMessageEvent",
                    "liveChatId": live_chat_id,
                    "textMessageDetails": {"messageText": chunk}
                }
            }
            youtube.liveChatMessages().insert(part="snippet", body=message_body).execute()
            print(f"✅ Sent to YouTube ({i+1}/{len(chunks)}): {chunk}")
            if len(chunks) > 1:
                time.sleep(1.5)
        except HttpError as e:
            print(f"❌ Failed to send message to YouTube: {e}")
        except Exception as e:
            print(f"❌ Unexpected error while sending message: {e}")

def get_bot_channel_id():
    try:
        response = youtube.channels().list(part="id", mine=True).execute()
        if response.get("items"):
            return response["items"][0]["id"]
        print("❌ Could not determine bot's channel ID.")
        return None
    except HttpError as e:
        print(f"❌ Error fetching bot's channel ID: {e}")
        return None

def get_live_chat_id():
    if config.get("manual_live_chat_id"):
        print("✅ Using manual live chat ID:", config["manual_live_chat_id"])
        return config["manual_live_chat_id"]
    try:
        response = youtube.liveBroadcasts().list(part="snippet,status",mine=True).execute()
        print(response.get("items"))

        for item in response.get("items", []):
            if item["status"]["lifeCycleStatus"] in ["live", "ready"]:
                live_chat_id = item["snippet"]["liveChatId"]
                print("✅ Auto-fetched live chat ID:", live_chat_id)
                return live_chat_id
        print("❌ No active or ready live broadcasts found.")
        return None
    except HttpError as e:
        print(f"❌ Error getting live chat ID: {e}")
        return None

# --- LIVE CHAT HANDLER ---
TRIGGER_COMMAND = "!ask"  # Customize trigger command here
def handle_live_chat():
    global BOT_CHANNEL_ID
    BOT_CHANNEL_ID = get_bot_channel_id()
    live_chat_id = get_live_chat_id()
    if not live_chat_id:
        print("❌ Cannot proceed without a live chat ID.")
        return

    page_token = None

    # Skip old messages at startup
    try:
        print("🔎 Skipping old messages...")
        response = youtube.liveChatMessages().list(liveChatId=live_chat_id, part="id").execute()
        for item in response.get("items", []):
            processed_message_ids.add(item["id"])
        page_token = response.get("nextPageToken")
        print(f"✅ Skipped {len(processed_message_ids)} old messages. Bot is now active.")
    except HttpError as e:
        print(f"⚠️ Could not skip old messages: {e}")

    print("🤖 Bot is running.")
    print(f"⚠️ Mode: Static replies work for any message. AI replies only for '{TRIGGER_COMMAND}'.")

    while True:
        try:
            response = youtube.liveChatMessages().list(
                liveChatId=live_chat_id,
                part="id,snippet,authorDetails",
                pageToken=page_token
            ).execute()

            for message in response.get("items", []):
                msg_id = message["id"]
                author_id = message["authorDetails"]["channelId"]
                user_text = message["snippet"]["displayMessage"]
                author_name = message["authorDetails"]["displayName"]

                if msg_id in processed_message_ids or author_id == BOT_CHANNEL_ID:
                    continue

                processed_message_ids.add(msg_id)
                print(f"💬 [{author_name}]: {user_text}")

                # 1️⃣ Check for static regex match first (works without !ask)
                reply = get_static_reply(user_text)
                if reply:
                    print(f"⚡ Static match found: {reply}")
                    full_reply = f"@{author_name} {reply}"
                    send_reply_to_youtube(live_chat_id, full_reply)
                    continue  # Skip AI if static reply matched

                # 2️⃣ If no static match, check if it starts with !ask
                if user_text.strip().lower().startswith(TRIGGER_COMMAND.lower()):
                    user_query = user_text.strip()[len(TRIGGER_COMMAND):].strip()
                    if not user_query:
                        continue
                    print(f"✨ Sending to AI: {user_query}")
                    reply = send_message_to_openai(user_query)
                    if reply:
                        full_reply = f"@{author_name} {reply}"
                        send_reply_to_youtube(live_chat_id, full_reply)

            page_token = response.get("nextPageToken")
            polling_interval = response.get("pollingIntervalMillis", 10000) / 1000.0
            time.sleep(polling_interval)

        except HttpError as e:
            if e.resp.status == 403:
                print(f"⚠️ 403 Forbidden: {e} — Possibly quota or stream ended.")
                time.sleep(60)
            else:
                print(f"❌ HTTP error: {e}")
                time.sleep(10)
        except Exception as e:
            print(f"❌ Unexpected error: {e}")
            time.sleep(10)


# --- FLASK HEALTH ENDPOINT ---
@app.route("/")
def index():
    return "✅ YouTube Chatbot is running."

# --- MAIN ---
if __name__ == "__main__":
    threading.Thread(target=handle_live_chat, daemon=True).start()
    app.run(host="0.0.0.0", port=11223)
