from brain.ai.router import AIRouter

router = AIRouter()

response = router.generate(

    task="chat",

    prompt="Introduce yourself in one sentence."

)

print(response)