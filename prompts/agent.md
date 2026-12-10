Use the available web and workspace tools to complete the task defined in the system and user instructions.

Workspace and execution interface:
- Downloaded resources are stored under /resources (read-only); write intermediate and output files under /work.
- Python runs offline; files in /work persist across calls, while in-memory variables do not.
- Save the complete collected table to /work/data_table.json (JSON array of row objects), the Python/Altair code to /work/chart.py, and the source log to /work/extraction_log.json (JSON object with source_urls).
- Submit the final output by calling final_answer(answer={"table_path": "work/data_table.json", "code_path": "work/chart.py", "log_path": "work/extraction_log.json"}) alone, rather than pasting a large JSON payload in a regular message.
