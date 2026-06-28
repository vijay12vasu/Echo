from brain.brain import Brain


class Heartbeat:

    def __init__(self):

        self.brain = Brain()

    def start(self):

        print("=" * 50)
        print("❤️  Echo is Awake")
        print("Type 'exit' to quit.")
        print("=" * 50)

        while True:

            user = input("\nYou: ")

            if user.lower() in ("exit", "quit"):

                print("\nEcho: Goodbye, Vijay.")
                break

            try:

                reply = self.brain.think(user)

                print(f"\nEcho: {reply}")

            except Exception as e:

                print("\nEcho Error:")
                print(e)