import os
import csv
import io
import re

from execution.files import is_protected_system_path

# Secure file signatures (magic bytes)
MAGIC_BYTES = {
    "pdf": b"%PDF",
    "zip_based": b"PK\x03\x04" # XLSX is a zip file containing XMLs
}

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
MAX_TEXT_LENGTH = 100000  # Characters (around 20-25k tokens)

class SecureDocumentReader:
    
    @staticmethod
    def _is_safe_path(path: str) -> bool:
        """Resolves symlinks and checks that path points to a safe user home or local data-drive location."""
        raw = str(path or "").strip().strip('"').strip("'")
        if not raw or ".." in re.split(r"[\\/]", raw):
            return False

        # Block UNC network shares explicitly before and after resolution
        if raw.startswith(r"\\") or raw.startswith("//"):
            return False

        real_path = os.path.normcase(os.path.realpath(raw))
        if real_path.startswith(r"\\"):
            return False

        # Block protected Windows directories and credential/dot-env files everywhere
        if is_protected_system_path(real_path):
            return False
        basename = os.path.basename(real_path)
        if basename == ".env" or basename.startswith(".env.") or basename in {"id_rsa", "id_ed25519", "credentials.json"}:
            return False

        user_home = os.path.normcase(os.path.realpath(os.path.expanduser("~"))).rstrip("\\/")
        system_drive = os.path.normcase(os.path.splitdrive(os.environ.get("SystemRoot") or r"C:\Windows")[0])

        restricted_subtrees = [
            os.path.join(user_home, "appdata"),
            os.path.join(user_home, ".ssh"),
            os.path.join(user_home, ".aws"),
            os.path.join(user_home, ".gemini"),
        ]
        for r in restricted_subtrees:
            r_norm = os.path.normcase(r).rstrip("\\/")
            if r_norm and (real_path == r_norm or real_path.startswith(r_norm + os.sep)):
                return False

        drive, _ = os.path.splitdrive(real_path)
        if drive:
            # Block special OS folders on any local drive ($Recycle.Bin, System Volume Information)
            drive_lower = drive.lower()
            for sys_folder in ("$recycle.bin", "system volume information"):
                prefix = os.path.normcase(os.path.join(drive_lower + os.sep, sys_folder))
                if real_path == prefix or real_path.startswith(prefix + os.sep):
                    return False

        # Safe if inside user home directory
        if real_path == user_home or real_path.startswith(user_home + os.sep):
            return True

        # Or safe if on another mounted local data drive (e.g. D:\) outside protected dirs/credentials
        if os.name == "nt" and drive and os.path.normcase(drive) != system_drive:
            return os.path.isdir(drive + os.sep)

        return False

    @staticmethod
    def _validate_file(path: str) -> str:
        """Validates existence, size, safety, and returns the real file type via magic bytes."""
        if not SecureDocumentReader._is_safe_path(path):
            raise PermissionError(f"Access to restricted system path denied: {path}")
            
        if not os.path.exists(path):
            raise FileNotFoundError(f"File not found: {path}")
            
        if os.path.getsize(path) > MAX_FILE_SIZE:
            raise ValueError(f"File exceeds maximum allowed size of 50MB.")
            
        with open(path, 'rb') as f:
            header = f.read(10)
            
        if header.startswith(MAGIC_BYTES["pdf"]):
            return "pdf"
        elif header.startswith(MAGIC_BYTES["zip_based"]):
            # For simplicity, if it's zip and has .xlsx extension, we treat it as Excel
            if path.lower().endswith(".xlsx"):
                return "xlsx"
            raise ValueError("Unsupported zip-based format. Only .xlsx is supported.")
            
        # CSV doesn't have reliable magic bytes, so we check if it's text and has .csv extension
        if path.lower().endswith(".csv"):
            return "csv"
            
        raise ValueError(f"Unsupported or unrecognized file signature at {path}")

    @classmethod
    def extract_metadata(cls, path: str) -> str:
        try:
            file_type = cls._validate_file(path)
            
            if file_type == "pdf":
                import fitz
                with fitz.open(path) as doc:
                    metadata = doc.metadata
                    pages = len(doc)
                    return (f"PDF Metadata:\n"
                            f"Title: {metadata.get('title', 'Unknown')}\n"
                            f"Author: {metadata.get('author', 'Unknown')}\n"
                            f"Pages: {pages}\n"
                            f"Format: {metadata.get('format', 'Unknown')}")
                            
            elif file_type == "xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                sheets = wb.sheetnames
                wb.close()
                return f"Excel Workbook with {len(sheets)} worksheets: {', '.join(sheets)}"
                
            elif file_type == "csv":
                with open(path, 'r', encoding='utf-8') as f:
                    lines = sum(1 for _ in f)
                return f"CSV File with approximately {lines} rows."
                
        except Exception as e:
            return f"Failed to extract metadata: {str(e)}"

    @classmethod
    def read_document(cls, path: str, section: str = None) -> str:
        """
        Reads document text. 
        For PDF, 'section' can be a page number (e.g. '1', '5') or 'all'.
        For Excel, 'section' can be a sheet name.
        """
        try:
            file_type = cls._validate_file(path)
            text_output = []
            
            if file_type == "pdf":
                import fitz
                with fitz.open(path) as doc:
                    if section and section.isdigit():
                        page_num = int(section) - 1
                        if 0 <= page_num < len(doc):
                            text_output.append(f"--- Page {section} ---")
                            text_output.append(doc[page_num].get_text())
                        else:
                            return f"Page {section} is out of bounds (1-{len(doc)})."
                    else:
                        for i in range(min(len(doc), 20)): # Cap at 20 pages if 'all' is requested to prevent overflow
                            text_output.append(f"--- Page {i+1} ---")
                            text_output.append(doc[i].get_text())
                        if len(doc) > 20:
                            text_output.append(f"... (Document truncated at 20 pages out of {len(doc)} to preserve memory. Request specific pages to read more.)")
                            
            elif file_type == "xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                target_sheet = section if section in wb.sheetnames else wb.sheetnames[0]
                ws = wb[target_sheet]
                
                text_output.append(f"--- Worksheet: {target_sheet} ---")
                
                row_count = 0
                for row in ws.iter_rows(values_only=True):
                    row_count += 1
                    if row_count > 1000:
                        text_output.append("... (Worksheet truncated at 1000 rows. Too large to extract fully.)")
                        break
                    
                    # Convert row to CSV-like string
                    row_str = " | ".join([str(cell) if cell is not None else "" for cell in row])
                    if row_str.replace(" | ", "").strip(): # Only append if row has data
                        text_output.append(row_str)
                wb.close()
                
            elif file_type == "csv":
                with open(path, 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    row_count = 0
                    for row in reader:
                        row_count += 1
                        if row_count > 1000:
                            text_output.append("... (CSV truncated at 1000 rows.)")
                            break
                        text_output.append(" | ".join(row))
            
            full_text = "\n".join(text_output)
            
            if len(full_text) > MAX_TEXT_LENGTH:
                return full_text[:MAX_TEXT_LENGTH] + "\n... (Text truncated due to massive size limit)."
                
            return full_text
            
        except Exception as e:
            return f"Failed to read document: {str(e)}"

    @classmethod
    def search_document(cls, path: str, query: str) -> str:
        try:
            file_type = cls._validate_file(path)
            query = query.lower()
            matches = []
            
            if file_type == "pdf":
                import fitz
                with fitz.open(path) as doc:
                    for i in range(len(doc)):
                        page_text = doc[i].get_text()
                        if query in page_text.lower():
                            # Extract surrounding context
                            lines = page_text.split('\n')
                            for line_idx, line in enumerate(lines):
                                if query in line.lower():
                                    start = max(0, line_idx - 1)
                                    end = min(len(lines), line_idx + 2)
                                    context = " ".join(lines[start:end])
                                    matches.append(f"Page {i+1}: ...{context.strip()}...")
                                    if len(matches) > 20: break
                        if len(matches) > 20: break
                        
            elif file_type == "xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                for sheet_name in wb.sheetnames:
                    ws = wb[sheet_name]
                    row_idx = 0
                    for row in ws.iter_rows(values_only=True):
                        row_idx += 1
                        row_str = " | ".join([str(c) if c is not None else "" for c in row])
                        if query in row_str.lower():
                            matches.append(f"Sheet '{sheet_name}' Row {row_idx}: {row_str}")
                            if len(matches) > 20: break
                    if len(matches) > 20: break
                wb.close()
                
            elif file_type == "csv":
                with open(path, 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    row_idx = 0
                    for row in reader:
                        row_idx += 1
                        row_str = " | ".join(row)
                        if query in row_str.lower():
                            matches.append(f"Row {row_idx}: {row_str}")
                            if len(matches) > 20: break
                            
            if not matches:
                return f"No matches found for '{query}'."
                
            return f"Found {len(matches)} matches (showing up to 20):\n" + "\n".join(matches)
            
        except Exception as e:
            return f"Search failed: {str(e)}"

# Exportable tool interfaces
def read_document_text(path: str, section: str = None) -> str:
    """Reads structured content from a PDF, Excel, or CSV document.
    'section' can be a specific page number for PDFs or a sheet name for Excel.
    If section is None, it reads the first 20 pages or first sheet.
    """
    return SecureDocumentReader.read_document(os.path.abspath(path), section)

def extract_document_metadata(path: str) -> str:
    """Retrieves metadata such as author, page count, or sheet names from a document."""
    return SecureDocumentReader.extract_metadata(os.path.abspath(path))

def search_document(path: str, query: str) -> str:
    """Searches for a specific text query within a PDF, Excel, or CSV document and returns the surrounding context."""
    return SecureDocumentReader.search_document(os.path.abspath(path), query)
