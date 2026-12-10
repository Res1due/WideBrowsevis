"""Five work tools and file/inline final submission; implementations live elsewhere."""
from __future__ import annotations


def smol_tools(workspace):
    from smolagents import tool

    @tool
    def search(query: str) -> dict:
        """Search public web with DeepSeek's independent Search API.
        Args:
            query: Search query of 1 to 128 characters; include entity, year and field when useful.
        """
        return workspace.search(query)

    @tool
    def fetch(urls: list[str]) -> dict:
        """Download one to ten public URLs; returns resource IDs, not complete content.
        Args:
            urls: HTTP(S) URLs for pages, reports, CSV/XLSX or API responses.
        """
        return workspace.fetch(urls)

    @tool
    def read_resource(resource_id: str, selector: str = '', offset: int = 0, limit: int = 8000) -> dict:
        """Inspect a downloaded resource in offline Docker, with bounded excerpts.
        Args:
            resource_id: Resource ID returned by fetch, e.g. R0001.
            selector: Empty for overview; PDF page:28 or forms; XLSX sheet:Name; JSON json:/1/0.
            offset: Character offset into the selected extracted content.
            limit: Maximum returned characters, from 1 to 16000.
        """
        return workspace.read_resource(resource_id, selector, offset, limit)

    @tool
    def run_python(code: str) -> dict:
        """Execute Python offline in temporary Docker. Files persist, variables do not.
        Args:
            code: Multi-line Python. Read originals from /resources, write artifacts under /work.
        """
        return workspace.run_python(code)

    @tool
    def render_chart(table_path: str, code_path: str) -> dict:
        """Trial-render the submitted table/code, returning errors without reference feedback.
        Args:
            table_path: Relative path such as work/data_table.json.
            code_path: Relative path such as work/chart.py. It must use injected df and assign chart.
        """
        return workspace.render_chart(table_path, code_path)

    return [search, fetch, read_resource, run_python, render_chart]


def final_answer_tool(workspace):
    """A real final tool: file references are resolved before final-answer checks."""
    from smolagents import Tool

    class FinalSubmissionTool(Tool):
        name = 'final_answer'
        description = ('Finish the task. Prefer reading complete artifacts from work/ files. '
                       'The tool returns the actual viz_code/data_table/extraction_log object to evaluation, '
                       'without requiring you to repeat all rows. Call this tool alone.')
        inputs = {'answer': {
            'type': 'object',
            'description': ('Use exactly table_path, code_path, log_path (recommended), OR exactly '
                            'viz_code, data_table, extraction_log (inline). Optionally add '
                            'row_reduction_reason only to explain a deliberate decrease since a previous submission. '
                            'Do not mix file and inline fields.'),
            'properties': {
                'table_path': {'type': 'string', 'description': 'Complete table JSON array, e.g. work/data_table.json.'},
                'code_path': {'type': 'string', 'description': 'Python/Altair source file, e.g. work/chart.py.'},
                'log_path': {'type': 'string', 'description': 'Source log JSON object, e.g. work/extraction_log.json.'},
                'viz_code': {'type': 'string'},
                'data_table': {'type': 'array', 'items': {'type': 'object'}},
                'extraction_log': {'type': 'object', 'properties': {
                    'source_urls': {'type': 'array', 'items': {'type': 'string'}}},
                    'required': ['source_urls']},
                'row_reduction_reason': {'type': 'string'}},
            # Enforce the two complete forms at runtime; keep the schema simple
            # for Gemini/Anthropic as well as OpenAI-compatible tool adapters.
            'additionalProperties': False}}
        output_type = 'object'

        def forward(self, answer: dict) -> dict:
            return workspace.prepare_submission(answer)

    return FinalSubmissionTool()
