import json
import time
import threading
from collections import deque
from flask import Flask
from openai import OpenAI
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# --- CONFIGURATION ---
# Load config from config.json
with open("config.json") as f:
    config = json.load(f)

# OpenAI setup
openai_client = OpenAI(
    api_key=config["openai_api_key"],
    base_url=config.get("openai_base_url") # Use .get for optional keys
)

# YouTube API setup
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]
creds = Credentials.from_authorized_user_file("token.json", SCOPES)
youtube = build("youtube", "v3", credentials=creds)

# Flask app
app = Flask(__name__)

# --- STATE MANAGEMENT ---
# Use a deque for efficient, fixed-size message history
messages = deque(maxlen=20) # Keeps the last 10 pairs of user/assistant messages
messages.append(
    {"role": "system", "content": "Act as a multilingual chatbot for a gaming livestream. Detect and respond in the same language: English, Hindi, or Hinglish. Keep replies under 160 characters. If the reply exceeds this limit, split it naturally into a new chat message."}
)

# Set to store IDs of messages we've already processed
processed_message_ids = set()

# The bot's own YouTube channel ID, to prevent it from replying to itself
BOT_CHANNEL_ID = None 

# The command to trigger the bot
TRIGGER_COMMAND = "!ask"

# --- OPENAI & YOUTUBE FUNCTIONS ---

def send_message_to_openai(user_message):
    """Sends the user message to OpenAI and returns the streamed reply."""
    messages.append({"role": "user", "content": user_message})
    reply = ""
    try:
        stream = openai_client.chat.completions.create(
            model=config["openai_model"],
            messages=list(messages), # Convert deque to list for API call
            stream=True
        )
        for chunk in stream:
            delta = chunk.choices[0].delta
            if delta and delta.content:
                reply += delta.content
        
        if reply:
            messages.append({"role": "assistant", "content": reply})
        return reply
    except Exception as e:
        print(f"❌ Error from OpenAI: {str(e)}")
        # Remove the user message that caused the error to prevent history pollution
        messages.pop() 
        return "Sorry, I encountered an error with the AI model."

def send_reply_to_youtube(live_chat_id, text):
    """Sends a reply to YouTube, splitting it into multiple messages if needed."""
    MAX_MSG_LENGTH = 200
    
    # Split the text into chunks of 200 characters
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
            
            # Add a small delay between sending multiple parts of a message
            if len(chunks) > 1:
                time.sleep(1.5)

        except HttpError as e:
            print(f"❌ Failed to send to YouTube: {e}")
        except Exception as e:
            print(f"❌ An unexpected error occurred while sending to YouTube: {e}")


def get_bot_channel_id():
    """Fetches the channel ID of the authenticated user (the bot)."""
    try:
        response = youtube.channels().list(part="id", mine=True).execute()
        if response.get("items"):
            return response["items"][0]["id"]
        else:
            print("❌ Could not determine bot's channel ID. The bot might reply to itself.")
            return None
    except HttpError as e:
        print(f"❌ Error fetching bot's channel ID: {e}")
        return None

def get_live_chat_id():
    """Finds the active live chat ID for the authenticated user."""
    if config.get("manual_live_chat_id"):
        print("✅ Using manual live chat ID:", config["manual_live_chat_id"])
        return config["manual_live_chat_id"]

    try:
        response = youtube.liveBroadcasts().list(
            part="snippet,status",
            mine=True
        ).execute()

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

# --- MAIN CHAT HANDLING LOGIC ---

# MODIFIED FUNCTION - PASTE THIS OVER YOUR OLD ONE

# MODIFIED FUNCTION - PASTE THIS OVER YOUR OLD ONE

def handle_live_chat():
    global BOT_CHANNEL_ID
    BOT_CHANNEL_ID = get_bot_channel_id()
    
    live_chat_id = get_live_chat_id()
    if not live_chat_id:
        print("❌ Cannot proceed without a live chat ID. Exiting chat handler.")
        return

    page_token = None
    
    # --- NEW: SKIP OLD MESSAGES ---
    try:
        print("🔎 Checking for old messages to skip...")
        response = youtube.liveChatMessages().list(
            liveChatId=live_chat_id,
            part="id"
        ).execute()
        
        for item in response.get("items", []):
            processed_message_ids.add(item["id"])
            
        # Get the page token to start fetching new messages from this point
        page_token = response.get("nextPageToken")
        print(f"✅ Skipped {len(processed_message_ids)} old messages. Bot is now active.")

    except HttpError as e:
        print(f"⚠️ Could not skip old messages: {e}. The bot may reply to recent chats.")
    # --- END OF NEW PART ---
    
    print("🤖 Bot is running. Waiting for messages...")
    print("⚠️ Mode: Replying to ALL messages.")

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

                print(f"✨ Responding to '{author_name}'...")
                reply = send_message_to_openai(user_text)
                
                if reply:
                    full_reply = f"@{author_name} {reply}"
                    send_reply_to_youtube(live_chat_id, full_reply)

            page_token = response.get("nextPageToken")
            polling_interval = response.get("pollingIntervalMillis", 10000) / 1000.0
            time.sleep(polling_interval)

        except HttpError as e:
            if e.resp.status == 403:
                print(f"⚠️ A 403 (Forbidden) error occurred. This could be a quota issue or the stream has ended. {e}")
                time.sleep(60) 
            else:
                print(f"❌ An HTTP error occurred: {e}")
                time.sleep(10)
        except Exception as e:
            print(f"❌ An unexpected error occurred in the main loop: {e}")
            time.sleep(10)# MODIFIED FUNCTION - PASTE THIS OVER YOUR OLD ONE

def handle_live_chat():
    global BOT_CHANNEL_ID
    BOT_CHANNEL_ID = get_bot_channel_id()
    
    live_chat_id = get_live_chat_id()
    if not live_chat_id:
        print("❌ Cannot proceed without a live chat ID. Exiting chat handler.")
        return

    page_token = None
    
    # --- NEW: SKIP OLD MESSAGES ---
    try:
        print("🔎 Checking for old messages to skip...")
        response = youtube.liveChatMessages().list(
            liveChatId=live_chat_id,
            part="id"
        ).execute()
        
        for item in response.get("items", []):
            processed_message_ids.add(item["id"])
            
        # Get the page token to start fetching new messages from this point
        page_token = response.get("nextPageToken")
        print(f"✅ Skipped {len(processed_message_ids)} old messages. Bot is now active.")

    except HttpError as e:
        print(f"⚠️ Could not skip old messages: {e}. The bot may reply to recent chats.")
    # --- END OF NEW PART ---
    
    print("🤖 Bot is running. Waiting for messages...")
    print("⚠️ Mode: Replying to ALL messages.")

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

                print(f"✨ Responding to '{author_name}'...")
                reply = send_message_to_openai(user_text)
                
                if reply:
                    full_reply = f"@{author_name} {reply}"
                    send_reply_to_youtube(live_chat_id, full_reply)

            page_token = response.get("nextPageToken")
            polling_interval = response.get("pollingIntervalMillis", 10000) / 1000.0
            time.sleep(polling_interval)

        except HttpError as e:
            if e.resp.status == 403:
                print(f"⚠️ A 403 (Forbidden) error occurred. This could be a quota issue or the stream has ended. {e}")
                time.sleep(60) 
            else:
                print(f"❌ An HTTP error occurred: {e}")
                time.sleep(10)
        except Exception as e:
            print(f"❌ An unexpected error occurred in the main loop: {e}")
            time.sleep(10)# --- FLASK WEB SERVER ---

@app.route("/")
def index():
    return "YouTube Chatbot is running."

if __name__ == "__main__":
    # Run the chatbot logic in a background thread
    threading.Thread(target=handle_live_chat, daemon=True).start()
    # Run the Flask app to keep the service alive and provide a health check endpoint
    app.run(host="0.0.0.0", port=11223)