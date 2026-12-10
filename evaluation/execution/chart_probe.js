// Headless signal/store tests are not DOM clicks. Every state starts a fresh View.
const fs = require('fs');
(async () => {
  const vega = await import('vega');
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const definitions = {}, signals = [], transforms = [];
  function catalog(node) {
    signals.push(...(node.signals || []));
    for (const d of node.data || []) for (const t of d.transform || []) transforms.push({source:d.name, ...t});
    for (const m of node.marks || []) {
      if (m.name && m.type !== 'group' && (!m.role || m.role === 'mark')) definitions[m.name] = {type:m.type, encode:m.encode || {}};
      catalog(m);
    }
  }
  catalog(input.vega);
  const selections = signals.flatMap(s => {
    const store = /vlSelectionResolve\("([^"]+)"/.exec(s.update || '')?.[1];
    if (!store) return [];
    const fields = signals.find(f => f.name === s.name + '_tuple_fields')?.value || [];
    return [{name:s.name, store, fields, dynamic_verification:fields.length && fields.every(f=>f.type==='E') ? 'store_injection' : 'untested_interval'}];
  }).filter((s,i,all)=>all.findIndex(t=>t.name===s.name)===i);
  const bindings = signals.filter(s=>s.bind).map(s=>({name:s.name, value:s.value, bind:s.bind}));
  async function run(state) {
    const errors = [], logger = vega.logger(vega.Error);
    logger.error = (...args)=>errors.push(args.map(String).join(' '));
    const loader = {load:async()=>{throw Error('External resources disabled');}, sanitize:async()=>{throw Error('External resources disabled');}};
    const view = new vega.View(vega.parse(input.vega), {renderer:'none',loader,logger}).initialize();
    try {
      await view.runAsync();
      for (const [k,v] of Object.entries(state.signals || {})) view.signal(k,v);
      if (state.point) {
        const s = selections.find(s=>s.name===state.point.name);
        view.change(s.store, vega.changeset().remove(()=>true).insert([{unit:state.point.unit || '',fields:s.fields,values:s.fields.map(f=>state.point.datum[f.field])}]));
      }
      await view.runAsync();
      if (errors.length) throw Error(errors.join('\n'));
      const marks = {};
      function walk(node, ancestors={}) {
        const datum = {...ancestors, ...(node.datum && typeof node.datum==='object' ? node.datum : {})};
        if (node.mark && node.mark.role === 'mark' && definitions[node.mark.name]) {
          const scales = {};
          const entries = node.mark.group?.context?.scales || {};
          for (const name in entries) {
            const s = entries[name].value;
            if (typeof s?.domain === 'function') scales[name] = {type:s.type,domain:s.domain(),range:s.range()};
          }
          (marks[node.mark.name] ||= []).push({datum, tooltip:node.tooltip ?? null,
            visible:node.opacity!==0 && node.defined!==false,
            scales, unit:node.mark.group?.name || '',
            geometry:Object.fromEntries(['x','x2','y','y2','width','height','fill','stroke','opacity','fillOpacity','strokeOpacity','strokeWidth','size','text','defined'].map(k=>[k,node[k] ?? null]))});
        }
        for (const child of node.items || []) walk(child,datum);
      }
      walk(view.scenegraph().root);
      return {id:state.id, request:state, marks};
    } catch (error) { return {id:state.id, request:state, error:String(error)}; }
    finally {view.finalize();}
  }
  const first = await run({id:'default'}), states = [first], queues = [];
  for (const s of bindings) {
    const b = s.bind;
    const choices = b.options || (Number.isFinite(b.min) && Number.isFinite(b.max) ? [b.min,b.max,(b.min+b.max)/2].map(v=>b.step ? b.min+Math.round((v-b.min)/b.step)*b.step : v) : []);
    const indices = [0,choices.length-1,Math.floor(choices.length/2)];
    const values = [...new Set(indices.map(i=>choices[i]).filter(v=>v!==undefined && JSON.stringify(v)!==JSON.stringify(s.value)))];
    queues.push(values.map((v,i)=>({id:s.name+':'+i,signals:{[s.name]:v}})));
  }
  const items = Object.values(first.marks || {}).flat();
  for (const s of selections.filter(s=>s.dynamic_verification==='store_injection')) {
    const candidates = items.filter(r=>s.fields.every(f=>Object.hasOwn(r.datum,f.field)));
    const seen = new Set();
    queues.push([0,Math.floor(candidates.length/2),candidates.length-1].flatMap((i,n)=> {
      const r=candidates[i]; if (!r) return [];
      const datum=Object.fromEntries(s.fields.map(f=>[f.field,r.datum[f.field]]));
      const key=JSON.stringify(datum); if(seen.has(key))return []; seen.add(key);
      return [{id:s.name+':point:'+n,point:{name:s.name,datum,unit:r.unit}}];
    }));
  }
  const requested = queues.reduce((n,q)=>n+q.length,1);
  while (states.length < input.max_states && queues.some(q=>q.length)) {
    for (const q of queues) if (q.length && states.length<input.max_states) states.push(await run(q.shift()));
  }
  process.stdout.write(JSON.stringify({definitions, transforms, bindings, selections, states,
    coverage:{tested_states:states.length,candidate_states:requested,truncated:states.length<requested},ui_untested_notice:true}));
})().catch(error=>{console.error(error.stack);process.exit(1);});
