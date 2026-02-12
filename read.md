# 📄 RPA Challenge OCR – Invoice Extraction with Position-Based Mapping

Script em Python para extrair informações de faturas (Invoices) usando Selenium + Tesseract OCR, com mapeamento inteligente baseado em posição (ROI), suportando dois layouts específicos.

O script acessa o site do desafio, captura a primeira fatura, extrai os dados relevantes e salva em um arquivo CSV.

---

# 🎯 Objetivo

Extrair os seguintes campos:

| Campo | Origem |
|------|--------|
| ID | Tabela do site |
| DueDate | Tabela do site |
| InvoiceNo | Imagem da fatura |
| InvoiceDate | Imagem da fatura |
| CompanyName | Imagem da fatura |


---

# 🧠 Estratégia utilizada

Em vez de aplicar OCR na imagem inteira (lento e sujeito a erro), o script utiliza uma abordagem otimizada baseada em posição (ROI – Region of Interest).

Cada template possui regiões fixas onde os dados aparecem. O script:

1. Detecta qual template está sendo usado
2. Executa OCR apenas nas regiões relevantes
3. Extrai os valores com Regex
4. Salva o resultado no CSV

Essa abordagem torna o script:

- Mais rápido
- Mais leve
- Mais preciso
- Mais confiável

---

# 🧩 Templates suportados

## Template 1 – Aenean LLC

Campos extraídos por posição:

| Campo | Região |
|-----|--------|
| CompanyName | Topo esquerdo |
| InvoiceNo | Topo direito |
| InvoiceDate | Topo direito |
| TotalDue | Parte inferior direita |

---

## Template 2 – Sit Amet Corp

Campos extraídos por posição:

| Campo | Região |
|-----|--------|
| CompanyName | Topo esquerdo |
| InvoiceNo | Topo direito |
| InvoiceDate | Topo direito |
| TotalDue | Área "Balance Due" |

---

# ⚙️ Tecnologias utilizadas

- Python 3.11 (maior estabilidade nessa versão)
- Selenium
- pytesseract
- OpenCV
- NumPy
- Requests
- Tesseract OCR Engine

---
# Criar o ambiente virtual
python -m venv venv

# Ativar o ambiente (Windows)
.\venv\Scripts\activate

# Instalar as bibliotecas
pip install selenium pytesseract opencv-python numpy requests

# Instalar as Tesseract

1. Instale o Tesseract usando o instalador do Windows disponível em: https://github.com/UB-Mannheim/tesseract/wiki

2. Observe o caminho do Tesseract a partir da instalação. O caminho de instalação padrão no momento desta edição era: C:\Program Files\Tesseract-OCR. Ele pode mudar, portanto, verifique o caminho de instalação.



4. Defina o caminho do Tesseract no script antes de chamá-lo image_to_string:

pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

3. pip install pytesseract

▶️ Execução
python prova_tesseract.py

Saída esperada:
resultado_final.csv

Exemplo:
ID,DueDate,InvoiceNo,InvoiceDate,CompanyName,TotalDue
akuhd3bd5npoffrhjhr87,18-12-2025,284228,2019-06-28,Aenean LLC,1800.00