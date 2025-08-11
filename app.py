from flask import Flask, request, jsonify, send_file
import re
from pathlib import Path
import pandas as pd
import pdfplumber
import tempfile
import os

app = Flask(__name__)

# ---- governorate variants map ----
GOV_MAP = {
    "Cairo": ["cairo", "al cairo", "القاهرة", "al qahirah", "al-qahirah", "qahirah"],
    "Giza": ["giza", "al giza", "الجيزة", "gizeh"],
    "Alexandria": ["alexandria", "alex", "الإسكندرية", "iskandariya", "iskandariyah"],
    "Port Said": ["port said", "portsaid", "بورسعيد"],
    "Suez": ["suez", "السويس"],
    "Damietta": ["damietta", "دمياط"],
    "Dakahlia": ["dakahlia", "دقهلية", "daqhliyah"],
    "Sharqia": ["sharqia", "sharkia", "sharkeya", "shakira", "الشرقية", "al sharqia", "ash sharqia"],
    "Gharbia": ["gharbia", "الغربية", "gharbeya"],
    "Kafr El Sheikh": ["kafr el sheikh", "كفر الشيخ"],
    "Beheira": ["beheira", "البحيرة", "al beheira"],
    "Matrouh": ["matrouh", "matruh", "مطروح"],
    "Ismailia": ["ismailia", "الاسماعيلية", "ismailiya"],
    "Monufia": ["monufia", "menoufia", "المنوفية"],
    "Qalyubia": ["qalyubia", "qalubia", "القليوبية", "qalyubiyya"],
    "Qena": ["qena", "قنا", "kena"],
    "Luxor": ["luxor", "الأقصر", "alqosr"],
    "Asyut": ["asyut", "assuit", "أسيوط"],
    "Sohag": ["sohag", "سوهاج"],
    "Minya": ["minya", "المنيا"],
    "Fayoum": ["fayoum", "faiyum", "الفيوم"],
    "Beni Suef": ["beni suef", "بني سويف"],
    "New Valley": ["new valley", "الوادي الجديد", "wadi al jadid"],
    "Red Sea": ["red sea", "البحر الأحمر", "redsea"],
    "North Sinai": ["north sinai", "شمال سيناء"],
    "South Sinai": ["south sinai", "جنوب سيناء"],
    "Aswan": ["aswan", "أسوان"]
}

CITY_TO_GOV = {
    "10th of ramadan": "Sharqia",
    "10th of ramadan city": "Sharqia",
    "ain shams": "Cairo",
    "al mokattam": "Cairo",
    "maadi": "Cairo",
    "nasr city": "Cairo",
    "new cairo": "Cairo",
    "dokki": "Giza",
    "helwan": "Cairo"
}

email_re = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
phone_re = re.compile(r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{2,4}\)?[\s\-]?)?\d{3,4}[\s\-]?\d{3,4}")

def normalize_text(s: str) -> str:
    if not s:
        return ""
    s = s.lower()
    s = re.sub(r"[^a-z0-9\u0600-\u06FF\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def extract_governorate(address_text: str) -> str:
    text = normalize_text(address_text)
    if not text:
        return ""
    for canonical, variants in GOV_MAP.items():
        for v in variants:
            if re.search(r"\b" + re.escape(v) + r"\b", text):
                return canonical
    for city, gov in CITY_TO_GOV.items():
        if re.search(r"\b" + re.escape(city) + r"\b", text):
            return gov
    parts = re.split(r"[,-]", address_text)
    parts = [p.strip() for p in parts if p.strip()]
    if parts:
        for part in parts[::-1]:
            pnorm = normalize_text(part)
            for canonical, variants in GOV_MAP.items():
                for v in variants:
                    if re.search(r"\b" + re.escape(v) + r"\b", pnorm):
                        return canonical
        last = parts[-1].strip()
        if 1 < len(last) <= 30:
            return last
    return ""

def find_email(text):
    fixed_text = re.sub(r"\s*@\s*", "@", text)
    fixed_text = re.sub(r"\s*\.\s*", ".", fixed_text)
    m = email_re.search(fixed_text)
    if m:
        return m.group(0).strip().lower()
    return ""

def find_phone(text):
    candidates = phone_re.findall(text)
    filtered = [c.strip() for c in candidates if len(re.sub(r'\D','',c)) >= 7]
    if not filtered:
        return ""
    filtered.sort(key=lambda s: len(re.sub(r'\D','',s)), reverse=True)
    return filtered[0]

def find_name(lines):
    job_keywords = [
        "engineer", "developer", "designer", "manager", "specialist", "officer",
        "consultant", "coordinator", "technician", "support", "analyst"
    ]
    for i, ln in enumerate(lines):
        low = ln.lower()
        if "name" in low or "full name" in low or "الاسم" in low:
            if ":" in ln:
                after = ln.split(":", 1)[1].strip()
                if after:
                    return after
            if i + 1 < len(lines) and len(lines[i+1].strip()) > 1:
                return lines[i+1].strip()
    candidates = []
    for ln in lines[:8]:
        s = ln.strip()
        if not s:
            continue
        if re.search(r"curriculum|cv|resume|السيرة", s, flags=re.I):
            continue
        if email_re.search(s) or phone_re.search(s):
            continue
        if any(job_kw.lower() in s.lower() for job_kw in job_keywords):
            continue
        candidates.append(s)
    if candidates:
        for c in candidates:
            if 2 <= len(c.split()) <= 6:
                return c
        return candidates[0]
    return ""

def process_pdf_file(path: Path):
    try:
        with pdfplumber.open(path) as pdf:
            pages_text = []
            for page in pdf.pages:
                t = page.extract_text()
                if t:
                    pages_text.append(t)
            text = "\n".join(pages_text).strip()
    except Exception:
        return {"file": path.name, "full_name":"", "phone":"", "email":"", "governorate":""}
    if not text:
        return {"file": path.name, "full_name":"", "phone":"", "email":"", "governorate":""}
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    joined = "\n".join(lines)
    gov = extract_governorate(joined)
    if not gov:
        addr_candidates = [ln for ln in lines if re.search(r"(address|addr|العنوان|city|,)", ln, flags=re.I)]
        if not addr_candidates:
            addr_candidates = lines[-6:]
        for ac in addr_candidates:
            g = extract_governorate(ac)
            if g:
                gov = g
                break
    return {
        "file": path.name,
        "full_name": find_name(lines),
        "phone": find_phone(joined),
        "email": find_email(joined),
        "governorate": gov
    }

@app.route("/", methods=["GET"])
def home():
    return "PDF CV Extractor API is running!"

@app.route("/upload", methods=["POST"])
def upload():
    if "files" not in request.files:
        return jsonify({"error": "No files uploaded"}), 400

    files = request.files.getlist("files")
    results = []
    for file in files:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            file.save(tmp.name)
            results.append(process_pdf_file(Path(tmp.name)))
            os.unlink(tmp.name)

    df = pd.DataFrame(results)

    output_csv = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    df.to_csv(output_csv.name, index=False, encoding="utf-8-sig")

    return send_file(output_csv.name, as_attachment=True, download_name="cv_results.csv")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
