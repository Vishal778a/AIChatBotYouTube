from google_auth_oauthlib.flow import InstalledAppFlow
import json

SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]

flow = InstalledAppFlow.from_client_secrets_file(
    "client_secret.json", SCOPES)

creds = flow.run_local_server(port=0)

# Save token
with open("token.json", "w") as token:
    token.write(creds.to_json())

print("✅ token.json has been saved.")
