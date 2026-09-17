import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from brain.brain import Brain

if __name__ == "__main__":
    brain = Brain()
    reply = brain.think("what's on my screen right now")

    print("\n--- ECHO'S REPLY ---")
    print(reply)
