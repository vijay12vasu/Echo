import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import asyncio
import io
import sys
from PIL import Image, ImageGrab

import pytest

try:
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    HAS_WINRT = True
except ImportError:
    HAS_WINRT = False

@pytest.mark.anyio
async def test_ocr():
    if not HAS_WINRT:
        pytest.skip("winrt not fully available")
    img = ImageGrab.grab()
    # reduce size for test
    img.thumbnail((800, 600))

    # Save PIL image to bytes
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    # Convert bytes to InMemoryRandomAccessStream
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(list(img_bytes))
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)

    # Decode
    decoder = await BitmapDecoder.create_async(stream)
    software_bitmap = await decoder.get_software_bitmap_async()

    # OCR
    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        pytest.skip("No OCR engine available for user languages")

    result = await engine.recognize_async(software_bitmap)
    print("OCR lines:")
    for line in result.lines:
        print(line.text)

if __name__ == "__main__":
    if not HAS_WINRT:
        print("winrt not fully available")
        sys.exit(1)
    asyncio.run(test_ocr())
