import os
import csv
import re
import requests
import cv2
import numpy as np
import pytesseract

from datetime import datetime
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

# ajuste se necessário
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# OCR padrão (bloco)
TESS_CONFIG = r"--oem 3 --psm 6"

# aceita: 2019-06-28  OU  Jun 26, 2019 / June 26, 2019
RE_DATE = re.compile(r"(\d{4}-\d{2}-\d{2}|[A-Za-z]{3,}\s+\d{1,2},\s*\d{4})")

# dinheiro com $ ou € ou sem símbolo
RE_MONEY = re.compile(r"(?:\$|€)?\s*\d+(?:,\d{3})*(?:\.\d{2})")
RE_MONEY_NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d{2})")  # 1500.00 / 17,310.00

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
    """Pré-processamento para OCR (bom pra texto pequeno)."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    thr = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY, 35, 10
    )
    return thr


def ocr_text(img_bgr, config=TESS_CONFIG):
    if img_bgr is None or img_bgr.size == 0:
        return ""
    txt = pytesseract.image_to_string(prep(img_bgr), lang="eng", config=config)
    return " ".join(txt.split())


def clean_money(value: str) -> str:
    """€1,800.00 / $17,310.00 / 1800.00 -> 1800.00 / 17310.00 / 1800.00"""
    if not value:
        return "N/A"
    v = value.strip().replace("$", "").replace("€", "")
    v = v.replace(",", "")
    v = re.sub(r"[^\d.]", "", v)
    return v if v else "N/A"


def money_to_float(value: str) -> float:
    try:
        return float(clean_money(value))
    except Exception:
        return -1.0


def normalize_date(date_str: str) -> str:
    """Normaliza para DD-MM-YYYY (sem /)."""
    if not date_str or date_str == "N/A":
        return "N/A"

    s = date_str.strip()

    # YYYY-MM-DD
    try:
        dt = datetime.strptime(s, "%Y-%m-%d")
        return dt.strftime("%d-%m-%Y")
    except ValueError:
        pass

    # Jun 26, 2019
    try:
        dt = datetime.strptime(s, "%b %d, %Y")
        return dt.strftime("%d-%m-%Y")
    except ValueError:
        pass

    # June 26, 2019
    try:
        dt = datetime.strptime(s, "%B %d, %Y")
        return dt.strftime("%d-%m-%Y")
    except ValueError:
        pass

    return "N/A"


def extract_company_stop_on_number(company_txt: str) -> str:
    """Pega nome até aparecer um token com número (ex: 'Aenean LLC 3217...' => 'Aenean LLC')."""
    if not company_txt:
        return "N/A"

    words = []
    for w in company_txt.split():
        if any(c.isdigit() for c in w):
            break
        words.append(w)

    return " ".join(words).strip() or "N/A"


def extract_invoice_no_from_text(text: str) -> str:
    """
    Extrai APENAS se vier depois de 'Invoice #' (não pega 2019 da data).
    """
    if not text:
        return "N/A"

    t = " ".join(text.split())

    m = re.search(r"\bINVOICE\b\s*#\s*(\d{3,})\b", t, re.IGNORECASE)
    if m:
        return m.group(1)

    # fallback seguro: só usa "# 123" se a palavra INVOICE aparece em algum lugar
    if re.search(r"\bINVOICE\b", t, re.IGNORECASE):
        m = re.search(r"#\s*(\d{3,})\b", t)
        if m:
            return m.group(1)

    return "N/A"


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
    inv_date = normalize_date(inv_date)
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
    OCR só em um ROI pequeno.
    """
    probe = crop_rel(img, 0.55, 0.05, 0.98, 0.30)
    t = ocr_text(probe).upper()
    return 2 if ("BALANCE" in t and "DUE" in t) else 1

def extract_total_template1(img) -> str:
    """
    Template 1 (Aenean): total está no rodapé da TABELA, canto direito (última linha).
    Estratégia: recorta só a região dos 3 valores (Subtotal/Tax/Total) e pega o último.
    """
    roi = crop_rel(img, 0.65, 0.55, 0.98, 0.74)
    if roi is None or roi.size == 0:
        return "N/A"

    # OCR focado em números/ponto (mais robusto e rápido)
    cfg = r'--oem 3 --psm 6 -c tessedit_char_whitelist=0123456789.,'
    txt = ocr_text(roi, config=cfg)

    monies = RE_MONEY_NUM.findall(txt)
    if not monies:
        # fallback: OCR normal
        txt2 = ocr_text(roi)
        monies = RE_MONEY_NUM.findall(txt2)

    if monies:
        # geralmente o último é o Total (linha de baixo)
        return clean_money(monies[-1])

    return "N/A"


def parse_template_1(img):
    """
    Template 1 (Aenean/invoicey)
    """
    roi_company = crop_rel(img, 0.05, 0.05, 0.45, 0.12)
    roi_top_right = crop_rel(img, 0.62, 0.05, 0.98, 0.22)
    roi_inv = crop_rel(img, 0.62, 0.09, 0.98, 0.20)

    company_txt = ocr_text(roi_company)
    top_right_txt = ocr_text(roi_top_right)
    inv_txt = ocr_text(roi_inv)

    company = extract_company_stop_on_number(company_txt)

    inv_no = extract_invoice_no_from_text(inv_txt)
    if inv_no == "N/A":
        inv_no = extract_invoice_no_from_text(top_right_txt)

    inv_date = "N/A"
    m = RE_DATE.search(top_right_txt)
    if m:
        inv_date = m.group(1)

    total_due = extract_total_template1(img)

    return inv_no, inv_date, company, total_due


def parse_template_2(img):
    """
    Template 2 (Sit Amet)
    """
    roi_company = crop_rel(img, 0.05, 0.08, 0.50, 0.14)
    roi_top_right = crop_rel(img, 0.62, 0.04, 0.98, 0.22)
    roi_balance = crop_rel(img, 0.55, 0.14, 0.98, 0.30)

    company_txt = ocr_text(roi_company)
    top_right_txt = ocr_text(roi_top_right)
    balance_txt = ocr_text(roi_balance)

    company = extract_company_stop_on_number(company_txt)

    inv_no = extract_invoice_no_from_text(top_right_txt)

    inv_date = "N/A"
    m = RE_DATE.search(top_right_txt)
    if m:
        inv_date = m.group(1)

    monies = RE_MONEY.findall(balance_txt)
    total_due = "N/A"
    if monies:
        monies.sort(key=money_to_float, reverse=True)
        total_due = clean_money(monies[0])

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
def safe_click_start(wait):
    """Se existir botão START, clica. Se não existir, ignora."""
    try:
        start = wait.until(EC.element_to_be_clickable((By.ID, "start")))
        start.click()
    except Exception:
        pass


def get_first_row_cols(wait):
    """Busca a primeira linha com 4 colunas (ID, DueDate, link)."""
    row = wait.until(EC.presence_of_element_located((By.XPATH, "//table[@id='tableSandbox']/tbody/tr[1]")))
    cols = row.find_elements(By.TAG_NAME, "td")
    if len(cols) < 4:
        raise RuntimeError("Primeira linha não possui colunas suficientes.")
    return cols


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
            cols = get_first_row_cols(wait)
        except TimeoutException:
            print("❌ Timeout: não carregou a tabela/primeira linha a tempo.")
            return
        except Exception as e:
            print(f"❌ Erro ao obter primeira linha: {e}")
            return

        row_id = cols[1].text.strip()
        due_date = cols[2].text.strip()  # já vem DD-MM-YYYY no site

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

        try:
            img_bytes = download_image_bytes(img_url)
            inv_no, inv_date, company, total_due = extract_invoice_fields(img_bytes)
            inv_no, inv_date, company, total_due = normalize_fields(inv_no, inv_date, company, total_due)
        except Exception as e:
            print(f"❌ Erro no processamento da fatura: {e}")
            inv_no, inv_date, company, total_due = "ERRO", "ERRO", "ERRO", "ERRO"

        try:
            file_exists = os.path.isfile(CSV_PATH)
            with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if not file_exists:
                    w.writerow(HEADERS)
                w.writerow([row_id, due_date, inv_no, inv_date, company, total_due])

        except PermissionError:
            print("❌ CSV está aberto/bloqueado. Feche o arquivo resultado_final.csv e tente novamente.")
            return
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
