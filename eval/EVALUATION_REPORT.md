# Stockly Signal Radar — Evaluation Report

- **Dataset**: `eval/labeled_dataset.json` (45 documents: 33 positives, 12 true negatives)
- **Ground Truth Signals**: 38 total (21 Direct, 17 Indirect)
- **Verifier Guardrail**: 55 raw matches -> 55 verified (0 dropped unverified)
- **ICP & Staffing Filter Accuracy**: 45/45 documents (100.0%)
- **Negative Document False-Positive Rate**: 0/12 (0.0%)
- **LLM Model**: `gemini-3.5-flash-lite` | Calls: `37` | Cache hits: `0` | Tokens: `48555` in / `3193` out | Cost: `$0.02255` | Errors: `4`

## Precision / Recall / F1 Summary

| Detection Track | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| **Direct (Regex/Keyword)** | 17 | 4 | 4 | 0.8095 | 0.8095 | 0.8095 |
| **Indirect (Gemini Structured)** | 10 | 17 | 7 | 0.3704 | 0.5882 | 0.4545 |
| **Overall Pipeline (Direct + Indirect + Verifier + ICP)** | 34 | 14 | 4 | 0.7083 | 0.8947 | 0.7907 |

## Identified Failure Cases (Top 3 Observed)

### Failure Case 1: False Positive (`pos_01` — Apex Precision Manufacturing)
- **Signal**: `emergency_purchases_expediting` (Indirect)
- **Expected**: material_shortages_disrupt_production, manual_daily_shortage_reports
- **Extracted Quote**: `Over the past two quarters, material shortages disrupted production across three CNC machining cells and caused assembly line delays.`
- **Document Excerpt**: "Materials Manager Apex Precision Manufacturing is seeking a Materials Manager in Columbus, OH. Over the past two quarters, material shortages disrupted production across three CNC machining cells and caused assembly line delays. You will ow..."

### Failure Case 2: False Positive (`pos_01` — Apex Precision Manufacturing)
- **Signal**: `knowledge_concentrated_in_few_employees` (Indirect)
- **Expected**: material_shortages_disrupt_production, manual_daily_shortage_reports
- **Extracted Quote**: `You will own daily clear-to-build reports in Excel and lead morning shortage calls with purchasing.`
- **Document Excerpt**: "Materials Manager Apex Precision Manufacturing is seeking a Materials Manager in Columbus, OH. Over the past two quarters, material shortages disrupted production across three CNC machining cells and caused assembly line delays. You will ow..."

### Failure Case 3: False Positive (`pos_03` — Beacon Robotics)
- **Signal**: `erp_modernization` (Indirect)
- **Expected**: safety_stock_and_lead_times_reviewed_periodically
- **Extracted Quote**: `Maintain static safety stock spreadsheets and update MRP parameters in NetSuite.`
- **Document Excerpt**: "Supply Chain Planner Conduct quarterly review of safety stock levels and vendor lead times across 2,400 purchased components. Maintain static safety stock spreadsheets and update MRP parameters in NetSuite...."
