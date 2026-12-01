# Sovereign UAE Document Intelligence Pipeline Evaluation Report

**Evaluation Timestamp:** `2026-12-01 16:04:40Z`  
**RAG embedding:** `FastEmbedMultilingualProvider` · RAG figures come from a small fixed set of 16 questions  
**Matching:** strict (whole value, case-insensitive). All documents are synthetic, so real-world accuracy will differ.  
**OCR Engine:** `tesseract`  
**Loaded Languages:** `ara, eng, osd`  
**Engine Available on Host:** `True`  
**Dataset Composition:** `150` pure raster documents (`40` clean, `110` degraded)  
**Compliance Standard:** UAE PDPL Federal Decree-Law No. 45/2021 (100% Synthetic, Zero Personal Data)  
**Honesty Verification:** Pure pixel inputs verified (zero SVG source, zero embedded metadata chunks, zero mock adapters)  

---

## 1. Executive Summary & KPIs

| Metric | Measured Value | Clean Subset | Degraded Subset | Compliance Target |
| :--- | :--- | :--- | :--- | :--- |
| **Total Evaluated Documents** | `150` | `40` | `110` | ≥ 150 |
| **Exact-Match Rate (All Fields)** | `78.7%` | `90.0%` | `74.5%` | Real-World Baseline |
| **Average Extraction Confidence** | `88.3%` | `93.0%` | `86.6%` | Calibrated |
| **Mean Latency / Doc** | `3049.2 ms` | - | - | < 2,500 ms |
| **p95 Latency** | `4404.4 ms` | - | - | < 3,500 ms |
| **Outbound Network Egress** | not measured by this harness | - | - | 0 |

---

## 2. In-Country Sovereign RAG Metrics

| RAG Metric | Measured Result | Benchmark Standard | Evaluation Status |
| :--- | :--- | :--- | :--- |
| **Recall@5 (Hybrid Vector + Lexical)** | **100.0%** | ≥ 85.0% | PASSED |
| **Mean Reciprocal Rank (MRR)** | **1.000** | ≥ 0.700 | PASSED |
| **Citation Correctness** | **87.5%** | 100.0% | **FAILED** |
| **Correct 'Not Found' Rate** | **100.0%** | ≥ 90.0% | PASSED |
| **Cross-Tenant Data Leakage** | **0.0%** | Strictly 0.0% | PASSED |

---

## 3. Document Type Breakdown

| Document Type | Total Samples | Exact Matches | Exact-Match Rate |
| :--- | :--- | :--- | :--- |
| `emirates_id` | 100 | 77 | **77.0%** |
| `uae_trade_license` | 25 | 19 | **76.0%** |
| `commercial_invoice` | 25 | 22 | **88.0%** |

---

## 4. Per-Field Extraction Accuracy

| Field Identifier | Total Tests | Overall Accuracy | Clean Acc | Degraded Acc |
| :--- | :--- | :--- | :--- | :--- |
| `company_name_ar` | 25 | **84.0%** | 100.0% | 80.0% |
| `company_name_en` | 25 | **92.0%** | 100.0% | 90.0% |
| `date_of_birth` | 100 | **96.0%** | 100.0% | 94.3% |
| `expiry_date` | 125 | **92.8%** | 100.0% | 90.0% |
| `id_number` | 100 | **92.0%** | 100.0% | 88.6% |
| `invoice_date` | 25 | **100.0%** | 100.0% | 100.0% |
| `invoice_number` | 25 | **92.0%** | 100.0% | 90.0% |
| `issuing_authority` | 25 | **84.0%** | 100.0% | 80.0% |
| `license_number` | 25 | **92.0%** | 100.0% | 90.0% |
| `name_ar` | 100 | **84.0%** | 86.7% | 82.9% |
| `name_en` | 100 | **95.0%** | 100.0% | 92.9% |
| `nationality` | 100 | **94.0%** | 100.0% | 91.4% |
| `sex` | 100 | **93.0%** | 100.0% | 90.0% |
| `supplier_name` | 25 | **92.0%** | 100.0% | 90.0% |
| `total_amount` | 25 | **96.0%** | 100.0% | 95.0% |
| `trn` | 25 | **96.0%** | 100.0% | 95.0% |
| `vat_amount` | 25 | **100.0%** | 100.0% | 100.0% |

---

## 5. Confidence Calibration Table

Evaluates empirical accuracy vs predicted confidence:

| Confidence Bucket | Total Predictions | Correct Predictions | Empirical Accuracy | Avg Predicted Conf |
| :--- | :--- | :--- | :--- | :--- |
| `0.90 - 1.00` | 812 | 802 | **98.8%** | 93.7% |
| `0.80 - 0.89` | 74 | 67 | **90.5%** | 87.2% |
| `0.70 - 0.79` | 16 | 15 | **93.8%** | 74.0% |
| `0.50 - 0.69` | 14 | 13 | **92.9%** | 59.8% |
| `< 0.50` | 59 | 5 | **8.5%** | 5.7% |

---

## 6. Latency Distribution

- **Minimum (p0):** `1861.13 ms`
- **Median (p50):** `2820.70 ms`
- **Average (Mean):** `3049.17 ms`
- **95th Percentile (p95):** `4404.35 ms`
- **Maximum (p100):** `19947.46 ms`

---

## 7. Real Degradation Analysis (110 Samples)

The 110 degraded synthetic documents include the following real-world optical degradations:
1. **Rotation & Skew:** Rotations up to ±8° tested.
2. **Gaussian Optical Blur:** Subtle lens blur (radius 0.7 - 1.3px).
3. **Grain & Noise:** Salt-and-pepper noise simulating low-cost phone sensors.
4. **Uneven Lighting:** Gradient illumination simulating shadows and card glare.
5. **JPEG Compression:** Re-encoded at quality factors down to 45.
6. **Low Resolution:** Bilinear downsampling simulating thumbnails and low-DPI scans.

---

## 8. Scope

- Inputs are raster PNGs; each is checked for SVG content and embedded answer keys.
- Extraction runs the same `LocalOCRAdapter` the product uses; no mock adapters.
