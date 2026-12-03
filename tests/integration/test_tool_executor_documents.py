import os
import pytest
import fitz
from brain.ai.tool_executor import ToolExecutor

@pytest.fixture
def doc_tool_executor():
    return ToolExecutor()

@pytest.fixture
def safe_pdf_path(tmp_path, monkeypatch):
    # To test ToolExecutor without hitting the path restriction, mock _is_safe_path
    from execution.documents import SecureDocumentReader
    monkeypatch.setattr(SecureDocumentReader, '_is_safe_path', lambda x: True)
    
    path = str(tmp_path / "test_executor.pdf")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), "ToolExecutor PDF Testing Content")
    doc.set_metadata({"title": "Test Title"})
    doc.save(path)
    doc.close()
    return path

class TestToolExecutorDocuments:
    
    def test_read_document_text_via_executor(self, doc_tool_executor, safe_pdf_path):
        res = doc_tool_executor.execute("read_document_text", {"path": safe_pdf_path})
        assert "ToolExecutor PDF Testing Content" in res
        assert "Error:" not in res
        
    def test_extract_metadata_via_executor(self, doc_tool_executor, safe_pdf_path):
        res = doc_tool_executor.execute("extract_document_metadata", {"path": safe_pdf_path})
        assert "Test Title" in res
        assert "Pages: 1" in res
        
    def test_search_document_via_executor(self, doc_tool_executor, safe_pdf_path):
        res = doc_tool_executor.execute("search_document", {"path": safe_pdf_path, "query": "Testing"})
        assert "Found 1 matches" in res
        assert "ToolExecutor PDF Testing Content" in res
        
    def test_unauthorized_path_enforcement(self, doc_tool_executor):
        # Do not bypass security for this test
        res = doc_tool_executor.execute("read_document_text", {"path": "C:\\Windows\\System32\\config\\SAM"})
        assert "Failed to read document: Access to restricted system path denied" in res
