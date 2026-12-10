"""One bounded evidence judgment, without per-case plans or alignment caches."""
from __future__ import annotations
import math
import random
import re
import tempfile
from pathlib import Path
from .. import common
from ..execution import rendering, l2_worker
from ..generation import native_api
from .l2_evidence import table_summary, runtime_profile, compare_states, bounded, compact


RUBRIC = ('Displayed values, labels, units, and data mappings must agree with the submitted table. '
          'Aggregation and missing-value handling must follow the task. '
          'Dynamic interactions explicitly required by the task must work.')


def validate_judgment(value, evidence):
    if not isinstance(value, dict) or set(value) != {'interaction_required_by_query','structure','data_fidelity','interaction','limitations','unverified','scoring_summary'}:
        raise common.APIError('Invalid L2 judgment fields')
    if not isinstance(value['scoring_summary'],str) or not value['scoring_summary'].strip():
        raise common.APIError('L2 scoring_summary must be a non-empty explanation')
    required = value['interaction_required_by_query']
    if type(required) is not bool or any(not isinstance(value[k], list) or any(not isinstance(s,str) for s in value[k]) for k in ('limitations','unverified')):
        raise common.APIError('Invalid L2 applicability or limitations')
    for name in ('structure', 'data_fidelity', 'interaction'):
        row = value[name]
        if name == 'interaction' and not required:
            if row is not None: raise common.APIError('Non-interactive task requires interaction=null')
            continue
        if not isinstance(row, dict) or set(row) != {'score','reason','evidence','basis'}:
            raise common.APIError('Invalid L2 dimension: ' + name)
        score = row['score']
        if type(score) not in (int,float) or not math.isfinite(score) or not 0 <= score <= 1 or not isinstance(row['reason'],str) or not row['reason'].strip():
            raise common.APIError('Invalid L2 score/reason: ' + name)
        basis = row['basis']
        if not isinstance(basis,list) or not basis:
            raise common.APIError('L2 dimensions must cite a task requirement or public rubric')
        for item in basis:
            if not isinstance(item,dict) or set(item) != {'source','quote'} or item['source'] not in {'query','rubric'} or not isinstance(item['quote'],str) or not item['quote'].strip():
                raise common.APIError('Invalid L2 requirement basis')
            origin = evidence.get('task',{}).get(item['source'],'')
            if ' '.join(item['quote'].split()) not in ' '.join(origin.split()):
                raise common.APIError('L2 requirement quote is absent from its declared source')
        refs = row['evidence']
        if not isinstance(refs,list) or not refs: raise common.APIError('L2 dimensions must cite evidence')
        for pointer in refs:
            if not isinstance(pointer,str) or not pointer.startswith('/'):
                raise common.APIError('Invalid L2 evidence pointer')
            node = evidence
            try:
                for token in pointer[1:].split('/'):
                    token = token.replace('~1','/').replace('~0','~')
                    if isinstance(node,list):
                        if not token.isdigit(): raise KeyError(token)
                        node = node[int(token)]
                    else: node = node[token]
            except (KeyError, IndexError, TypeError):
                raise common.APIError('Unknown L2 evidence pointer: ' + pointer) from None
    weights = {'structure': .30, 'data_fidelity': .50, 'interaction': .20} if required else {'structure': .375,'data_fidelity': .625}
    return {**value, 'status':'complete', 'score':100 * sum(value[k]['score'] * w for k,w in weights.items()),
            'weights':weights, 'ui_untested_notice':True,
            'method':'code-led computation review and runtime presentation evidence; not exhaustive cell matching'}


def response_format(evidence):
    # Cite existing sections/items rather than asking the judge to invent deep paths.
    refs = []
    for root, section in evidence.items():
        for key, value in section.items():
            pointer = '/' + root + '/' + key.replace('~','~0').replace('/','~1')
            refs.append(pointer)
            if isinstance(value,list):
                refs.extend(pointer + '/' + str(i) for i in range(len(value)))
    bases = []
    for source in ('query','rubric'):
        text = evidence.get('task',{}).get(source,'')
        quotes = [' '.join(part.split()) for part in re.split(r'(?<=[。；;!?！？])\s*|(?<=\.)\s+',text) if part.strip()]
        if quotes:
            bases.append({'type':'object','properties':{'source':{'type':'string','enum':[source]},
                'quote':{'type':'string','enum':quotes}},'required':['source','quote'],'additionalProperties':False})
    dimension = {'type':'object','properties':{
        'score':{'type':'number','minimum':0,'maximum':1},'reason':{'type':'string'},
        'evidence':{'type':'array','items':{'type':'string','enum':refs},'minItems':1},
        'basis':{'type':'array','minItems':1,'items':{'anyOf':bases}}},
        'required':['score','reason','evidence','basis'],'additionalProperties':False}
    properties = {'interaction_required_by_query':{'type':'boolean'},'structure':{'$ref':'#/$defs/dimension'},'data_fidelity':{'$ref':'#/$defs/dimension'},
        'interaction':{'anyOf':[{'$ref':'#/$defs/dimension'},{'type':'null'}]},
        'limitations':{'type':'array','items':{'type':'string'}},'unverified':{'type':'array','items':{'type':'string'}},
        'scoring_summary':{'type':'string'}}
    return {'type':'json_schema','name':'l2_judgment','strict':True,
            'schema':{'type':'object','$defs':{'dimension':dimension},'properties':properties,'required':list(properties),'additionalProperties':False}}


def perturbations(code, table, baseline, image):
    experiments = []
    if len(table) >= 4:
        experiments.append(('drop_rows', [r for i,r in enumerate(table) if i % 5 != 0]))
    shuffled = list(table); random.Random(0).shuffle(shuffled)
    experiments.append(('shuffle_rows', shuffled))
    results = []
    with tempfile.TemporaryDirectory(prefix='widevis-l2-perturb-') as temp:
        for name, rows in experiments:
            try:
                spec = rendering.render(code, rows, Path(temp) / name, image=image, spec_only=True)
                observed = l2_worker.probe(spec, image, max_states=1)
                diff = compare_states(baseline, observed['states'][0])
                results.append({'experiment':name, 'input_rows':len(rows), **diff})
            except common.SubmissionError as exc:
                results.append({'experiment':name, 'status':'inconclusive', 'error':str(exc)[-1200:]})
    return {'interpretation':'Observations only; no automatic hardcode/ordering penalty', 'experiments':results}


def calculation_evidence(code, table, spec, image, budget=6000):
    try:
        with tempfile.TemporaryDirectory(prefix='widevis-l2-calculation-') as temp:
            destination = Path(temp)
            replay = rendering.render(code,table,destination,image=image,spec_only=True,capture_calculation=True)
            if replay != spec:
                return {'status':'inconclusive','frames':[],'reason':'Replayed spec differs from the scored spec; samples cannot be attributed to that chart'}
            captured = common.strict_json((destination / 'calculation.json').read_text())
            result = bounded(captured,budget)
            for frame in result['frames']:
                frame['sampled_rows']=len(frame['samples'])
                frame['truncated']=frame['sampled_rows']<frame['row_count']
            return result
    except common.SubmissionError as exc:
        return {'status':'inconclusive','frames':[],'reason':str(exc)[-1000:]}


def input_budget(payload, limit=260000):
    try:
        import tiktoken
    except ImportError as exc:
        raise common.SetupError('Install host dependencies: python -m pip install -r evaluation/requirements.txt') from exc
    text = compact({'input':payload['input'],'text':payload['text']})
    tokens = len(tiktoken.get_encoding('o200k_base').encode(text, disallowed_special=()))
    return {'limit_tokens':limit, 'estimated_tokens':tokens + 1024, 'allowance_tokens':1024,
            'tokenizer':'o200k_base', 'within_budget':tokens + 1024 <= limit}


def score_l2(description, table, spec, *, code, config, output):
    output = Path(output); output.mkdir(parents=True,exist_ok=True)
    # Explicitly invalidate derived artifacts; never reuse alignment or old evidence.
    for name in ('task_plan.json','alignment.json','chart.vega.json','observed.json','l2_states.json','expected_data.json','observed_data.json','interaction_results.json',
                 'l2_table_summary.json','l2_probe.json','l2_perturbations.json','l2_report.json',
                 'l2_judge_request.json','l2_judge_raw_response.json','l2_judge_api.json','l2_calculation.json','l2_chart.json'):
        (output / name).unlink(missing_ok=True)
    report = {'status':'incomplete', 'score':None, 'ui_untested_notice':True}
    try:
        settings = config.get('l2', {})
        chart = {'spec':spec, 'coverage':{'complete':True, 'chars':len(compact(spec))}}
        common.save_json(output / 'l2_chart.json',chart)
        summary = table_summary(table, spec, settings.get('table_chars',6000))
        common.save_json(output / 'l2_table_summary.json',summary)
        observed = l2_worker.probe(spec, config['docker_image'], settings.get('max_states',6))
        profile = runtime_profile(observed, spec, settings.get('probe_chars',24000))
        common.save_json(output / 'l2_probe.json',profile)
        if observed['states'][0].get('error'):
            raise common.SetupError('L2 default-state observation failed: ' + observed['states'][0]['error'])
        calculation = calculation_evidence(code,table,spec,config['docker_image'],settings.get('table_chars',6000))
        common.save_json(output / 'l2_calculation.json',calculation)
        mutations = bounded(perturbations(code, table, observed['states'][0], config['docker_image']), settings.get('perturbation_chars',6000))
        common.save_json(output / 'l2_perturbations.json',mutations)
        evidence = {'task':{'id':description['id'],'query':description['query'],'attributes':description['attributes'],'rubric':RUBRIC,
                    'viz_code':{'text':code,'total_chars':len(code),'shown_chars':len(code),'truncated':False},
                    'delivery':{'table_provided':True,'code_provided':bool(code),'vegalite_provided':True,
                                'offline_html_present':(output / 'generated/chart.html').is_file(),
                                'png_present':(output / 'generated/chart.png').is_file()}},
                    'table':summary,'chart':chart,'probe':profile,'perturbations':mutations,'calculation':calculation}
        prompt = (common.ROOT / 'prompts/l2_judge.md').read_text()
        if not prompt.strip(): raise common.SetupError('Empty prompts/l2_judge.md')
        format_spec = response_format(evidence)
        payload = {'model':config['judge_model'],'input':[
            {'role':'system','content':prompt},{'role':'user','content':compact(evidence)}],
            'text':{'format':format_spec},'max_output_tokens':8192,'store':False}
        budget = input_budget(payload,settings.get('input_tokens',260000))
        report['input_budget'] = budget
        common.save_json(output / 'l2_judge_request.json',{'model':config['judge_model'],'prompt':prompt,'evidence':evidence,
                                                         'evidence_chars':len(compact(evidence)), 'response_format':format_spec,
                                                         'input_budget':budget})
        if not budget['within_budget']:
            raise common.SetupError(f'L2 input exceeds budget: {budget["estimated_tokens"]} estimated tokens > {budget["limit_tokens"]}; full chart retained locally, no judge request sent')
        body = native_api.api_post('openai',payload,output,'l2_judge',config=config)
        report = validate_judgment(common.strict_json(native_api.response_text(body, common.APIError)),evidence)
        report['input_budget'] = budget
        report['coverage'] = {'table':summary['evidence_budget'],'probe':profile['evidence_budget'],
                              'states':observed['coverage'],'perturbations':mutations['evidence_budget'],'chart':chart['coverage']}
    except common.BillingError:
        report['error'] = 'billing_exhausted; stopped without retrying the run'
        raise
    except (common.SetupError, common.APIError, OSError, ValueError, TypeError, KeyError) as exc:
        report['error'] = type(exc).__name__ + ': ' + str(exc)
    finally:
        common.save_json(output / 'l2_report.json',report)
    return report
