import unittest
from brain.ai.registry import CapabilityRegistry, CapabilityCategory

class TestCapabilityRegistry(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry()

    def test_core_always_included(self):
        caps = self.registry.select_capabilities_for_task("hello")
        categories = [c.category for c in caps]
        self.assertIn(CapabilityCategory.CORE, categories)

    def test_browser_selection(self):
        caps = self.registry.select_capabilities_for_task("search the web for python 3.12")
        categories = [c.category for c in caps]
        self.assertIn(CapabilityCategory.BROWSER, categories)

    def test_filesystem_selection(self):
        caps = self.registry.select_capabilities_for_task("create a new document and write hello")
        categories = [c.category for c in caps]
        self.assertIn(CapabilityCategory.FILESYSTEM, categories)

    def test_offline_mode_filters_browser(self):
        caps = self.registry.select_capabilities_for_task("search the web for python 3.12", is_offline=True)
        categories = [c.category for c in caps]
        self.assertNotIn(CapabilityCategory.BROWSER, categories)

    def test_get_schemas(self):
        caps = self.registry.select_capabilities_for_task("search the web for python 3.12")
        schemas = self.registry.get_schemas_for_capabilities(caps)
        schema_names = [s["function"]["name"] for s in schemas]
        self.assertIn("search_web", schema_names)
        self.assertIn("set_reminder", schema_names) # Core tool
        # Should not have filesystem tools
        self.assertNotIn("create_word_document", schema_names)

    def test_get_tools(self):
        caps = self.registry.select_capabilities_for_task("search the web for python 3.12")
        tools = self.registry.get_tools_for_capabilities(caps)
        tool_names = [t.__name__ for t in tools]
        self.assertIn("search_web", tool_names)
        self.assertIn("set_reminder", tool_names)
        self.assertNotIn("create_word_document", tool_names)

if __name__ == '__main__':
    unittest.main()
