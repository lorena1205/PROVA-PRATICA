import os
import csv
import re
import requests
import cv2
import numpy as np
import pytesseract

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, WebDriverException
from requests.exceptions import RequestException


# =========================
# CONFIG
# =========================
URL = "https://rpachallengeocr.azurewebsites.net/"
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(PROJECT_DIR, "resultado_final.csv")
HEADERS = ["ID", "DueDate", "InvoiceNo", "InvoiceDate", "CompanyName", "TotalDue"]

# ✅ Ajuste se o caminho do seu Tesseract for diferente
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

TESS_CONFIG = r"--oem 3 --psm 6"

RE_DATE = re.compile(r"(\d{4}-\d{2}-\d{2}|[A-Za-z]{3,}\s+\d{1,2},\s*\d{4})")
RE_MONEY_US = re.compile(r"\$?\s*\d{1,3}(?:,\d{3})*(?:\.\d{2})")
RE_INVNO = re.compile(r"(?:INVOICE\s*#?\s*|#\s*)(\d{3,})", re.IGNORECASE)


# =========================
# HELPERS
# =========================
def validate_tesseract():
    path = pytesseract.pytesseract.tesseract_cmd
    if not path or not os.path.exists(path):
        raise RuntimeError(
            "Tesseract não encontrado. Ajuste pytesseract.pytesseract.tesseract_cmd "
            "para o caminho do tesseract.exe."
        )


def setup_driver():
    opt = Options()
    opt.add_argument("--start-maximized")
    return webdriver.Chrome(options=opt)


def crop_rel(img, x1, y1, x2, y2):
    """Recorte por porcentagem (0..1)."""
    h, w = img.shape[:2]
    X1, Y1 = int(w * x1), int(h * y1)
    X2, Y2 = int(w * x2), int(h * y2)
    if X2 <= X1 or Y2 <= Y1:
        return None
    return img[Y1:Y2, X1:X2]


def prep(img_bgr):
    """Pré-processamento leve."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    thr = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY, 31, 8
    )
    return thr


def ocr_text(img_bgr):
    if img_bgr is None or img_bgr.size == 0:
        return ""
    txt = pytesseract.image_to_string(prep(img_bgr), lang="eng", config=TESS_CONFIG)
    return " ".join(txt.split())


def clean_money_us(s):
    """$17,310.00 -> 17310.00"""
    if not s:
        return "N/A"
    s = s.replace("$", "").strip()
    s = s.replace(",", "")
    s = re.sub(r"[^\d.]", "", s)
    return s if s else "N/A"


def money_to_float(s):
    try:
        return float(clean_money_us(s))
    except Exception:
        return -1.0


def download_image_bytes(img_url: str) -> bytes:
    try:
        r = requests.get(img_url, timeout=25)
        r.raise_for_status()
        if not r.content:
            raise RuntimeError("Download da imagem retornou vazio.")
        return r.content
    except RequestException as e:
        raise RuntimeError(f"Falha ao baixar imagem: {e}") from e


def decode_image(img_bytes: bytes):
    img = cv2.imdecode(np.frombuffer(img_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("Falha ao decodificar imagem (cv2.imdecode retornou None).")
    return img


def normalize_fields(inv_no, inv_date, company, total_due):
    inv_no = inv_no if (inv_no and inv_no.isdigit()) else "N/A"
    inv_date = inv_date if (inv_date and RE_DATE.search(inv_date)) else "N/A"
    company = company.strip() if company else "N/A"

    if total_due != "N/A":
        try:
            float(total_due)
        except Exception:
            total_due = "N/A"

    return inv_no, inv_date, company, total_due


# =========================
# TEMPLATE LOGIC (2 PADRÕES)
# =========================
def detect_template(img):
    """
    Template 2 tem 'Balance Due' no topo direito.
    OCR só em um ROI pequeno (rápido).
    """
    probe = crop_rel(img, 0.55, 0.05, 0.98, 0.30)
    t = ocr_text(probe).upper()
    return 2 if ("BALANCE" in t and "DUE" in t) else 1


def parse_template_1(img):
    """
    Template 1 (Aenean/invoicey)
    """
    roi_company = crop_rel(img, 0.05, 0.05, 0.40, 0.16)
    roi_top_right = crop_rel(img, 0.62, 0.05, 0.98, 0.22)
    roi_total = crop_rel(img, 0.55, 0.62, 0.98, 0.78)

    company_txt = ocr_text(roi_company)
    top_right_txt = ocr_text(roi_top_right)
    total_txt = ocr_text(roi_total)

    # CompanyName: pega poucas palavras do topo esquerdo (evita endereço)
    company = " ".join(company_txt.split()[0:4]).strip() or "N/A"

    inv_no = "N/A"
    m = RE_INVNO.search(top_right_txt)
    if m:
        inv_no = m.group(1)

    inv_date = "N/A"
    m = RE_DATE.search(top_right_txt)
    if m:
        inv_date = m.group(1)

    # TotalDue: pega maior dinheiro dentro do bloco do total
    monies = RE_MONEY_US.findall(total_txt)
    total_due = "N/A"
    if monies:
        monies.sort(key=money_to_float, reverse=True)
        total_due = clean_money_us(monies[0])

    return inv_no, inv_date, company, total_due


def parse_template_2(img):
    """
    Template 2 (Sit Amet)
    """
    roi_company = crop_rel(img, 0.05, 0.08, 0.45, 0.20)
    roi_top_right = crop_rel(img, 0.62, 0.04, 0.98, 0.22)
    roi_balance = crop_rel(img, 0.55, 0.14, 0.98, 0.30)

    company_txt = ocr_text(roi_company)
    top_right_txt = ocr_text(roi_top_right)
    balance_txt = ocr_text(roi_balance)

    company = " ".join(company_txt.split()[0:4]).strip() or "N/A"

    inv_no = "N/A"
    m = RE_INVNO.search(top_right_txt)
    if m:
        inv_no = m.group(1)

    inv_date = "N/A"
    m = RE_DATE.search(top_right_txt)
    if m:
        inv_date = m.group(1)

    monies = RE_MONEY_US.findall(balance_txt)
    total_due = "N/A"
    if monies:
        monies.sort(key=money_to_float, reverse=True)
        total_due = clean_money_us(monies[0])

    return inv_no, inv_date, company, total_due


def extract_invoice_fields(img_bytes):
    img = decode_image(img_bytes)
    template = detect_template(img)
    if template == 2:
        return parse_template_2(img)
    return parse_template_1(img)


# =========================
# SELENIUM (SÓ 1ª LINHA)
# =========================
def get_first_row_cols(driver, wait):
    """
    Garante que a primeira linha existe e tem pelo menos 4 colunas.
    Faz pequenas tentativas para evitar timing.
    """
    last_err = None
    for _ in range(3):
        try:
            row = wait.until(EC.presence_of_element_located(
                (By.XPATH, "//table[@id='tableSandbox']/tbody/tr[1]")
            ))
            cols = row.find_elements(By.TAG_NAME, "td")
            if len(cols) >= 4:
                return cols
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Tabela não carregou com dados suficientes. {last_err}")


def safe_click_start(wait):
    """
    Se existir botão START, clica. Se não existir ou já estiver rodando, ignora.
    """
    try:
        start = wait.until(EC.element_to_be_clickable((By.ID, "start")))
        start.click()
    except Exception:
        pass


# =========================
# MAIN
# =========================
def run():
    validate_tesseract()

    driver = setup_driver()
    try:
        driver.get(URL)
        wait = WebDriverWait(driver, 30)

        safe_click_start(wait)

        try:
            cols = get_first_row_cols(driver, wait)
        except TimeoutException:
            print("❌ Timeout: não carregou a tabela/primeira linha a tempo.")
            return
        except Exception as e:
            print(f"❌ Erro ao obter primeira linha: {e}")
            return

        # Campos da tabela
        row_id = cols[1].text.strip()
        due_date = cols[2].text.strip()

        # Link da imagem
        try:
            link_el = cols[3].find_element(By.TAG_NAME, "a")
            img_url = link_el.get_attribute("href")
            if not img_url:
                raise RuntimeError("href do link da imagem está vazio.")
        except NoSuchElementException:
            print("❌ Não encontrou o link da imagem na coluna da tabela.")
            return
        except Exception as e:
            print(f"❌ Erro ao ler link da imagem: {e}")
            return

        # Processamento OCR da imagem
        try:
            img_bytes = download_image_bytes(img_url)
            inv_no, inv_date, company, total_due = extract_invoice_fields(img_bytes)
            inv_no, inv_date, company, total_due = normalize_fields(inv_no, inv_date, company, total_due)
        except Exception as e:
            print(f"❌ Erro no processamento da fatura: {e}")
            inv_no, inv_date, company, total_due = "ERRO", "ERRO", "ERRO", "ERRO"

        # Grava CSV
        try:
            file_exists = os.path.isfile(CSV_PATH)
            with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if not file_exists:
                    w.writerow(HEADERS)
                w.writerow([row_id, due_date, inv_no, inv_date, company, total_due])
        except Exception as e:
            print(f"❌ Erro ao gravar CSV: {e}")
            return

        print("✅ Linha gravada:", [row_id, due_date, inv_no, inv_date, company, total_due])
        print("📄 CSV:", CSV_PATH)

    except WebDriverException as e:
        print(f"❌ Erro no Chrome/Selenium: {e}")
    finally:
        driver.quit()


if __name__ == "__main__":
    run()
