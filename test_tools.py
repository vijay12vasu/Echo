from brain.ai.router import AIRouter
from brain.ai.tools import AVAILABLE_TOOLS


router = AIRouter()

response, tools_used = router.generate_with_tools(
    prompt=(
        "Create a word document called 'test_notes' titled 'Test Notes' "
        "with the content 'This is a test paragraph.\n"
        "This is a second paragraph.'"
    ),
    tools=AVAILABLE_TOOLS
)

print("Tools used:", tools_used)
print("Response:", response)