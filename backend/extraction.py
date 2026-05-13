import re
import os
import pdfplumber
import pytesseract
from PIL import Image
import io

def clean_number(text):
    text = text.replace(",", "")
    try:
        # Handle cases like "USD 46,500.00" -> remove USD
        text = re.sub(r'[^0-9.]', '', text)
        return float(text)
    except:
        return None


def extract_all_numbers(text):
    pattern = r"\b\d{1,3}(?:,\d{3})*(?:\.\d{2})?\b"
    matches = re.findall(pattern, text)
    numbers = []
    for m in matches:
        value = clean_number(m)
        if value and value > 1:
            numbers.append(value)
    return numbers


def find_total_near_keywords(text):
    lines = text.split("\n")
    candidates = []

    for line in lines:
        lower = line.lower()
        if any(k in lower for k in ["total", "grand", "amount due", "net amount", "total due"]):
            nums = extract_all_numbers(line)
            if nums:
                candidates.extend(nums)

    return candidates


def extract_document_total(text):
    if not text:
        return None

    # 1️⃣ Try keyword-based extraction
    keyword_totals = find_total_near_keywords(text)
    if keyword_totals:
        return max(keyword_totals)

    # 2️⃣ Fallback: take largest number in last 25% of document
    lines = text.split("\n")
    last_section = "\n".join(lines[int(len(lines) * 0.75):])
    numbers = extract_all_numbers(last_section)

    if numbers:
        return max(numbers)

    # 3️⃣ Final fallback: largest number in document
    numbers = extract_all_numbers(text)
    if numbers:
        return max(numbers)

    return None

def find_text_coordinates(file_path, search_text):
    """
    Locates text in a document and returns [ymin, xmin, ymax, xmax] 
    normalized to a 1000x1000 grid.
    """
    if not os.path.exists(file_path):
        return None
    
    _, ext = os.path.splitext(file_path.lower())
    search_str = str(search_text).strip()
    if not search_str: return None

    try:
        if ext == ".pdf":
            with pdfplumber.open(file_path) as pdf:
                page = pdf.pages[0]
                width, height = page.width, page.height
                # Try exact word match first
                words = page.extract_words()
                for w in words:
                    # Case-insensitive partial match for robustness
                    if search_str.lower() in w['text'].lower() or w['text'].lower() in search_str.lower():
                        return [
                            int(max(0, min(1000, w['top'] / height * 1000))),
                            int(max(0, min(1000, w['x0'] / width * 1000))),
                            int(max(0, min(1000, w['bottom'] / height * 1000))),
                            int(max(0, min(1000, w['x1'] / width * 1000)))
                        ]
        
        elif ext in (".png", ".jpg", ".jpeg", ".tiff", ".webp"):
            img = Image.open(file_path)
            w, h = img.size
            # Limit image size if extremely large to avoid Tesseract hang
            if w > 4000 or h > 4000:
                img.thumbnail((4000, 4000))
                w, h = img.size

            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            for i in range(len(data['text'])):
                if search_str.lower() in data['text'][i].lower() or data['text'][i].lower() in search_str.lower():
                    return [
                        int(max(0, min(1000, data['top'][i] / h * 1000))),
                        int(max(0, min(1000, data['left'][i] / w * 1000))),
                        int(max(0, min(1000, (data['top'][i] + data['height'][i]) / h * 1000))),
                        int(max(0, min(1000, (data['left'][i] + data['width'][i]) / w * 1000)))
                    ]
    except Exception as e:
        print(f"[COORDINATE ERROR] {str(e)} for search term '{search_str}'")
    
    return None