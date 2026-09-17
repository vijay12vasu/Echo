import os
import pytest
import csv
from execution.documents import SecureDocumentReader

# Helper to create temporary test files
@pytest.fixture
def temp_files(tmp_path):
    pdf_path = str(tmp_path / "test.pdf")
    xlsx_path = str(tmp_path / "test.xlsx")
    csv_path = str(tmp_path / "test.csv")
    txt_path = str(tmp_path / "test.txt")
    
    # Create valid PDF
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Hello PDF World. This is a secret message.")
    doc.set_metadata({"title": "Test Document", "author": "EchoAI"})
    doc.save(pdf_path)
    doc.close()
    
    # Create valid Excel
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Name", "Age", "Role"])
    ws.append(["Alice", 30, "Engineer"])
    ws.append(["Bob", 25, "Designer"])
    wb.save(xlsx_path)
    wb.close()
    
    # Create valid CSV
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["ID", "Status"])
        writer.writerow(["100", "Active"])
        writer.writerow(["101", "Inactive"])
        
    # Create invalid extension spoof (TXT disguised as PDF)
    fake_pdf_path = str(tmp_path / "fake.pdf")
    with open(fake_pdf_path, "w") as f:
        f.write("I am not a real PDF.")
        
    yield {
        "pdf": pdf_path,
        "xlsx": xlsx_path,
        "csv": csv_path,
        "fake_pdf": fake_pdf_path
    }

@pytest.fixture
def bypass_path_security(monkeypatch):
    """Mocks path safety for functional tests so they can run in arbitrary temp dirs."""
    monkeypatch.setattr(SecureDocumentReader, '_is_safe_path', lambda x: True)

class TestSecureDocumentReader:
    
    def test_signature_validation(self, temp_files, bypass_path_security):
        assert SecureDocumentReader._validate_file(temp_files["pdf"]) == "pdf"
        assert SecureDocumentReader._validate_file(temp_files["xlsx"]) == "xlsx"
        assert SecureDocumentReader._validate_file(temp_files["csv"]) == "csv"
        
        with pytest.raises(ValueError, match="Unsupported or unrecognized file signature"):
            SecureDocumentReader._validate_file(temp_files["fake_pdf"])
            
    def test_metadata_extraction(self, temp_files, bypass_path_security):
        pdf_meta = SecureDocumentReader.extract_metadata(temp_files["pdf"])
        assert "Test Document" in pdf_meta
        assert "EchoAI" in pdf_meta
        assert "Pages: 1" in pdf_meta
        
        xlsx_meta = SecureDocumentReader.extract_metadata(temp_files["xlsx"])
        assert "1 worksheets: Data" in xlsx_meta
        
        csv_meta = SecureDocumentReader.extract_metadata(temp_files["csv"])
        assert "approximately 3 rows" in csv_meta
        
    def test_read_document_text(self, temp_files, bypass_path_security):
        pdf_text = SecureDocumentReader.read_document(temp_files["pdf"])
        assert "Hello PDF World" in pdf_text
        
        xlsx_text = SecureDocumentReader.read_document(temp_files["xlsx"])
        assert "Name | Age | Role" in xlsx_text
        assert "Alice | 30 | Engineer" in xlsx_text
        
        csv_text = SecureDocumentReader.read_document(temp_files["csv"])
        assert "ID | Status" in csv_text
        assert "100 | Active" in csv_text
        
    def test_search_document(self, temp_files, bypass_path_security):
        pdf_search = SecureDocumentReader.search_document(temp_files["pdf"], "secret")
        assert "Found 1 matches" in pdf_search
        assert "secret message" in pdf_search
        
        xlsx_search = SecureDocumentReader.search_document(temp_files["xlsx"], "designer")
        assert "Found 1 matches" in xlsx_search
        assert "Bob" in xlsx_search
        
        csv_search = SecureDocumentReader.search_document(temp_files["csv"], "inactive")
        assert "Found 1 matches" in csv_search
        assert "101 | Inactive" in csv_search
        
    def test_path_traversal_prevention(self, tmp_path, monkeypatch):
        # We don't bypass security here, we test it.
        # Force the user_home to be a known safe dir so we can test traversal OUT of it
        safe_home = str(tmp_path / "home")
        os.makedirs(safe_home, exist_ok=True)
        monkeypatch.setattr(os.path, 'expanduser', lambda x: safe_home)
        
        # 1. Allowed file inside authorized directory
        allowed_path = os.path.join(safe_home, "allowed.pdf")
        assert SecureDocumentReader._is_safe_path(allowed_path) is True
        
        # 2. Files outside authorized directory
        outside_path = str(tmp_path / "outside.pdf")
        assert SecureDocumentReader._is_safe_path(outside_path) is False
        
        # 3. Path traversal attempting to escape safe_home
        traversal_path = os.path.join(safe_home, "..", "escaped.pdf")
        assert SecureDocumentReader._is_safe_path(traversal_path) is False
        
        # 4. Windows UNC Paths
        assert SecureDocumentReader._is_safe_path(r"\\server\share\file.pdf") is False
        assert SecureDocumentReader._is_safe_path("//server/share/file.pdf") is False
        
        # 5. Case Variation
        case_var_path = os.path.join(safe_home.upper(), "CaSe.PdF")
        assert SecureDocumentReader._is_safe_path(case_var_path) is True
        
        # 6. Sensitive Subdirectories inside home
        appdata_path = os.path.join(safe_home, "AppData", "Local", "temp.pdf")
        assert SecureDocumentReader._is_safe_path(appdata_path) is False
        
        # 7. Symlink escaping home
        symlink_path = os.path.join(safe_home, "link.pdf")
        # In tests we can just mock realpath instead of creating actual symlinks for x-platform safety
        monkeypatch.setattr(os.path, 'realpath', lambda x: outside_path if "link.pdf" in x else os.path.abspath(x))
        assert SecureDocumentReader._is_safe_path(symlink_path) is False
        
        # 8. Nonexistent files still trigger FileNotFoundError from _validate_file
        with pytest.raises(FileNotFoundError):
            SecureDocumentReader._validate_file(allowed_path)
            
    def test_malformed_and_encrypted(self, tmp_path, bypass_path_security):
        malformed_pdf = tmp_path / "broken.pdf"
        # Write valid magic bytes but garbage content
        malformed_pdf.write_bytes(b"%PDF-1.4\nGarbage data that is not a real PDF")
        
        # Test metadata extraction handles it gracefully
        res = SecureDocumentReader.extract_metadata(str(malformed_pdf))
        assert "Failed to extract metadata" in res
        
        # Test text extraction handles it gracefully
        res2 = SecureDocumentReader.read_document(str(malformed_pdf))
        assert "Failed to read document" in res2
            

