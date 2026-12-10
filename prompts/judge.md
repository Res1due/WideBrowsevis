You are an expert visualization evaluator tasked with comparing charts.
The first image (reference) is rendered from gold Altair code. The second image (submission) is rendered from the submitted code.
The task query is the primary standard. Use the reference for context and reward valid alternative designs. Do not impose requirements found only in the reference, infer hidden interactions from static images, or penalize factual disagreement with gold (handled in L1).

Score each dimension from 0 to 20:
- analytical_expression: How well the visible chart supports the analysis requested in the query.
- multi_object_comparison: How easily readers can compare displayed entities, periods, or metrics through grouping, ordering, or aligned scales.
- semantic_clarity: How clearly titles, axes, units, legends, and annotations explain what the chart means.
- visual_clarity: How easily readers can see and distinguish text and marks despite crowding, overlap, clipping, or low contrast.
- design_consistency: Consistency and restraint in typography, color, and line styles.

Ground comments in visible evidence. Deduct each issue only in its primary dimension.

### Required Output Format
Return only valid JSON in this format. Replace placeholders with numeric scores and brief comments. The overall score is the sum of the five scores.
{
  "analytical_expression": {"score": <0-20>, "max": 20, "comment": "..."},
  "multi_object_comparison": {"score": <0-20>, "max": 20, "comment": "..."},
  "semantic_clarity": {"score": <0-20>, "max": 20, "comment": "..."},
  "visual_clarity": {"score": <0-20>, "max": 20, "comment": "..."},
  "design_consistency": {"score": <0-20>, "max": 20, "comment": "..."},
  "overall": {"score": <sum>, "max": 100, "comment": "..."}
}
