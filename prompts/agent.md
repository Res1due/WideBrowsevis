Use the available web and workspace tools to complete the task defined in the system and user instructions.

Workspace and execution interface:
- Downloaded resources are stored under /resources (read-only); write intermediate and output files under /work.
- Python runs offline; files in /work persist across calls, while in-memory variables do not.
- Save the complete collected table to /work/data_table.json (JSON array of row objects), the Python/Altair code to /work/chart_code.py, and the source URLs to /work/sources.json (JSON array of URL strings).
- Submit the final output by calling final_answer(answer={"table_path": "work/data_table.json", "code_path": "work/chart_code.py", "sources_path": "work/sources.json"}) alone, rather than pasting a large JSON payload in a regular message.

- Save usable partial data and actual source URLs as soon as they are available. Update the saved table as collection progresses, especially at checkpoint reminders. Preserve intermediate files needed for joins and analysis. During the final 15 steps, use downloaded resources and focus on completing and checking the delivery files.
