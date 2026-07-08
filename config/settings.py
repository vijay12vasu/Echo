import os
from dotenv import load_dotenv

# Reads the .env file in the project root and loads its contents as
# environment variables - this is what lets the two lines below find
# the real key values without them ever being written in this file.
load_dotenv()

GEMINI_API_KEY = os.getenv("")
GROQ_API_KEY = os.getenv("")