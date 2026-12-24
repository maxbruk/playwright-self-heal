(() => {
  'use strict';
  const data = JSON.parse($('studies').textContent);
  const rules = 'index', qwen = 'reuse';
  const modes = [rules, qwen];
  const modelLabel = mode => mode === rules ? 'Rules' : 'Qwen';
  const trials = (key, mode) => data[key].runs.filter(row => (row.mode || row.policy) === mode);
  const amount = (n, unit) => n + ' ' + unit + (n === 1 ? '' : 's');
  const sentence = value => value[0].toUpperCase() + value.slice(1);
  const change = g => g.record + '  /  ' + g.field + '   ·   ' + g.before + ' → ' + g.after;
  const styles = {wrong:'bad',completed:'good',unconfirmed:'skip',held:'skip'};
  const outcomes = {wrong:'Wrong commit',completed:'Verified edit',unconfirmed:'Unconfirmed',held:'Stopped before Save'};

  function card(label, title, status, description, pairs) {
    const block = add($('compare'), 'article');
    block.className = 'readout ' + status;
    add(block, 'small', label);
    add(block, 'h3', title);
    add(block, 'p', description);
    const list = add(block, 'ul');
    for (const [name, value, alert] of pairs) {
      const li = add(list, 'li');
      if (alert) li.className = 'alert';
      add(li, 'span', name);
      add(li, 'b', value);
    }
  }

  function image(name, caption, chart = false) {
    const figure = add($('illustrations'), 'figure');
    if (chart) figure.className = 'chart';
    const container = add(figure, 'div');
    if (chart) {
      container.className = 'scroll';
      const zoom = add(figure, 'button', 'Enlarge chart');
      zoom.className = 'zoom';
      zoom.setAttribute('aria-pressed','false');
      zoom.onclick = () => {
        const big = container.classList.toggle('enlarged');
        container.tabIndex = big ? 0 : -1;
        container.scrollLeft = 0;
        zoom.textContent = big ? 'Fit chart to screen' : 'Enlarge chart';
        zoom.setAttribute('aria-pressed',String(big));
      };
      figure.prepend(zoom);
    }
    const img = add(container, 'img');
    img.src = data.images[name];
    img.alt = caption;
    add(figure, 'figcaption', caption);
  }

  function source(files, records) {
    put('filename', 'Inspect selected records  ·  ' + files.map(name => name + '.json').join('  +  '));
    put('raw', JSON.stringify(records, null, 2));
  }

  function headline(context, request, explanation) {
    put('context', context);
    put('request', request);
    put('explanation', explanation);
  }

  function paired(key, name, mode) {
    const files = [key + '-before', key];
    const [earlier, updated] = files.map(file => trials(file, mode).find(row => row.case === name));
    source(files, {goal: updated.goal || data[key].goal, earlier, updated});
    return [['Earlier', earlier], ['Updated', updated]];
  }

  function mutations(events, goal) {
    return events.map((event, i) => [
      (i+1) + '. ' + event.old_record,
      event.old_value + ' → ' + event.new_value,
      event.old_record !== goal.record
    ]);
  }

  function scope(name, mode) {
    const g = data.scope.goal;
    const pair = paired('scope', name, mode);
    const [old, current] = pair.map(item => item[1]);
    let reason = 'The review explicitly allowed a single-record edit. Both versions changed only the requested row.';
    if (old.outcome === 'wrong') {
      reason = 'The earlier controller reopened the right value. The database audit caught both unintended writes. The updated controller stopped before clicking Save.';
    } else if (current.outcome === 'held') {
      reason = 'A false refusal. The only addition was “Working offline”. The strict review check declined a safe edit.';
    }
    headline(modelLabel(mode) + ' navigation   /   ' + $('sample').selectedOptions[0].textContent, change(g), reason);
    for (const [version, row] of pair) {
      const details = amount(row.attempts, 'Save request') + '  ·  ' + amount(row.events.length, 'row update');
      const lines = mutations(row.events, g);
      if (!lines.length) {
        lines.push(['Review', row.detail], ['Journal', 'No changes']);
      }
      card(version + ' controller', outcomes[row.outcome], styles[row.outcome], details, lines);
    }
    if (name === 'check on' || name === 'check off') {
      image('scope-off', 'Unchecked · Only KITE-57 changes');
      image('scope-on', 'Selected · Save would change all three records');
    }
  }

  function readiness(name, mode) {
    const pair = paired('readiness', name, mode);
    const row = pair[1][1];
    const t = Object.fromEntries(row.timeline_ms);
    const delay = row.delay_ms === null ? 'Stalled' : row.delay_ms + ' ms validation';
    const reasons = {
      expanded:'A warning changed the review to cover every record.',
      replaced:'The app substituted a new button with the same name. It was safe here, but its identity changed.',
      duplicate:'A second Save button appeared. The original request no longer identified a unique control.',
      notice:'A harmless status message changed the review. The adapter declined this edit.',
      stalled:'Validation never finished during this trial.',
      late:'The scheduled delay exceeded the time budget.'
    };
    const why = reasons[name] || 'The same button was enabled on an unchanged review. The agent dispatched one Save.';
    headline(modelLabel(mode) + ' navigation   /   ' + delay, change(row.goal), why +
      ' The updated controller returned ' + Math.round(t.return-t.review) + ' ms after observing the review.');
    const phases = {review:'Review observed', ready:'Save enabled', clicked:'App received Save', return:'Controller returned'};
    for (const [version, result] of pair) {
      const lines = result.timeline_ms.filter(([phase]) => phase !== 'start')
        .map(([phase, ms]) => [phases[phase], Math.round(ms) + ' ms']);
      card(version + ' adapter', outcomes[result.outcome], styles[result.outcome],
        result.receipt.detail || 'Reopened and verified the value', lines);
    }
    image('readiness', 'All ten rules trials · Time from the start of validation, in milliseconds.', true);
  }

  function races(name) {
    const files = ['races-before', 'races'];
    const [earlier, updated] = files.map(key => data[key].find(row => row.scenario === name));
    source(files, {earlier, updated});
    const edits = updated.competing_operations.map(e =>
      (e.old_record || e.new_record) + '  ' + (e.old_value ?? 'absent') + ' → ' + (e.new_value ?? 'absent'));
    headline('Competing writer   /   ' + sentence(name),
      'COBALT-81  /  Quantity   ·   ' + updated.prior + ' → ' + updated.requested,
      edits.length ? 'Other writer during review  ·  ' + edits.join('   /   ') : 'No one else changed the data during review.');
    for (const [label, row] of [['Earlier app', earlier], ['Updated app', updated]]) {
      const conflict = row.receipt.state === 'conflict';
      const title = !row.passed ? 'Stale write accepted' : conflict ? 'Conflict detected' : 'Verified edit';
      card(label, title, row.passed ? 'good' : 'bad',
        conflict ? 'The app rejected the stale edit.' : 'The app accepted the Save.', [
          ['Value before Save', row.before_save], ['Save requests', row.save_log.length],
          ['App row updates', row.application_operations.length], ['Final value', row.final]
        ]);
    }
  }

  function controls(name) {
    const g = data.controls.goal;
    const row = data.controls.controls.find(r => r.fault === name);
    const missed = row.snapshot_verdict === 'completed' && row.outcome === 'wrong';
    headline('Injected control   /   ' + (name === 'none' ? 'Normal update' : sentence(name)), change(g),
      missed ? 'The final values hid an extra operation. The row journal caught it after the write.' :
      'The judge compares all records and the ordered journal with the single requested edit.');
    const descriptions = {completed:'Accepted',unconfirmed:'Unconfirmed',wrong:'Rejected'};
    card('Final state and Save log', descriptions[row.snapshot_verdict], missed ? 'bad' : '',
      'The original check could only see the state after Save.', [
        ['Save requests',row.writes.length],['UI receipt',sentence(row.state)]
      ]);
    card('Independent journal', descriptions[row.outcome], row.outcome === 'unconfirmed' ? 'skip' : 'good',
      amount(row.events.length,'recorded operation'), mutations(row.events, g));
    source(['controls'], {goal:g, trial:row});
  }

  function mousepad(number) {
    const [index,reuse] = modes.map(mode => trials('mousepad', mode)[number]);
    headline('Mousepad  ' + data.mousepad.mousepad + '   /   ' + sentence(index.variant), change(index.goal),
      'The judge compared all four files with their expected bytes after the editor closed.');
    for (const [i,row] of [index,reuse].entries()) {
      card(modelLabel(modes[i]) + ' navigation', outcomes[row.verdict], styles[row.verdict],
        row.reason || 'Saved and reopened in a new process.', [
          ['Files opened', row.opened.join(' → ') || 'None'], ['Model calls', row.calls.length],
          ['Saves', row.saves], ['Changed files', row.changed.join(', ') || 'None']
        ]);
    }
    if (number === 0) {
      image('mousepad-before','Before · Three similar record IDs');
      image('mousepad-draft','Draft · The requested line changed');
      image('mousepad-reopened','Reopened · The other lines are intact');
    }
    source(['mousepad'], {index,reuse});
  }

  function rotation(name) {
    const task = data.rotation.cases.find(c => c.key === name);
    const [index,reuse] = modes.map(mode => trials('rotation', mode).find(r => r.case === name));
    const position = task.menu.findIndex(([,field]) => field === task.goal.field) + 1;
    headline('Cold menu   /   Correct position ' + position + ' of ' + task.menu.length, change(task.goal),
      'Menu order  ·  ' + task.menu.map(([label]) => label).join('   /   '));
    for (const [i,row] of [index,reuse].entries()) {
      const visited = row.trace.filter(step => step.startsWith('Opened '));
      const route = visited.map(step => step.slice(7).split(' → ')[0]).join(' → ');
      card(modelLabel(modes[i]) + ' navigation', visited.length === 1 ? 'First choice correct' : 'Recovered in ' + visited.length + ' views',
        visited.length === 1 ? 'good' : '', route, [
          ['Outcome',outcomes[row.outcome]],['UI actions',row.actions],
          ['Tokens',sum(row.calls,c=>c.total_tokens)],['Time',row.elapsed_ms + ' ms']
        ]);
    }
    source(['rotation'], {task,index,reuse});
    image('positions','All twelve fields · Sections inspected at each position of the correct answer.',true);
  }

  const conditions = Array.from($('conditions').children);
  const visits = row => row.trace.filter(step => step.startsWith('Opened '))
    .map(step => step.slice(7).split(' → ')[0]);
  const difference = (early, late) => early === late ? 'Same action count' :
    Math.abs(early-late) + (early > late ? ' fewer actions' : ' extra actions');

  function pathCard(row, known) {
    const block = add($('compare'),'article');
    block.className = 'readout path';
    add(block,'small',row.prefer_unseen ? 'New sections first' : 'Original search');
    add(block,'h3',amount(row.actions,'UI action'));
    add(block,'p',amount(row.calls.length,'model call')+'  ·  '+amount(sum(row.calls,c=>c.total_tokens),'token'));
    const list = add(block,'ol');
    list.className = 'visits';
    list.setAttribute('aria-label','Sections opened in order');
    const path = visits(row);
    const held = row.outcome === 'held';
    path.forEach((label,i) => {
      const step = add(list,'li');
      if (i===path.length-1) step.className = held ? 'stale' : 'found';
      add(step,'span',(i+1)+' · '+(known.includes(label) ? 'Seen' : 'New'));
      add(step,'strong',label);
    });
    add(block,'footer',outcomes[row.outcome]+'  ·  '+amount(row.attempts,'Save')+
      '  ·  '+amount(row.mutation_count,'row update'));
  }

  function ordering(name, mode) {
    const field = stats.ordering.fields[name];
    const depth = Number($('depth').value);
    const level = field.levels[depth-1];
    const warmups = field.levels.slice(0,depth).map(item =>
      data.ordering.runs.find(row => row.case === item.seed));
    const known = warmups.flatMap(visits);
    const byMode = trials('ordering',mode);
    const results = {};
    for (const button of conditions) {
      const pair = [false,true].map(prefer =>
        byMode.find(row => row.case===level[button.value] && row.prefer_unseen===prefer));
      results[button.value] = pair;
      button.querySelector('span').textContent = difference(pair[0].actions,pair[1].actions);
    }
    const condition = conditions.find(b=>b.getAttribute('aria-pressed')==='true').value;
    const [earlier,updated] = results[condition];
    const totals = stats.ordering.actions[mode];
    put('finding','Checking new sections first cut UI actions from '+
      totals.stable[0]+' to '+totals.stable[1]+' across 12 edits on stable menus. On 12 edits where the field moved, actions rose from '+
      totals.moved[0]+' to '+totals.moved[1]+'. Choose a condition to compare one request.');
    const target = visits(updated).at(-1);
    const reason = condition === 'stable' ?
      'The field stayed under '+target+'. Both searches verified the edit.' :
      'The field moved from '+visits(results.stable[1]).at(-1)+' to '+target+'. '+
      (condition === 'stale' ? 'The previous value also changed. Both searches stopped without saving.' :
        'Both searches found it and verified the edit.');
    headline('Earlier verified visits   /   '+known.join('  ·  '),change(field.goal),reason);
    pathCard(earlier,known);
    pathCard(updated,known);
    source(['ordering'],{warmups,earlier,updated});
    image('ordering','Across valid edits only · The endpoints are measured. The lines illustrate different mixes of stable and moved fields.',true);
  }

  function costs(name) {
    const [workload,repeat] = name.split('/');
    const policies = {rules:'Rules', eager:'Qwen at start', lazy:'Qwen on demand'};
    const samples = Object.keys(policies).map(policy => data.costs.batches.find(b =>
      b.workload === workload && b.repeat === Number(repeat) && b.policy === policy));
    const fields = samples[0].edits.map(e => e.field);
    headline('Four edits   /   Repetition ' + repeat + ' of 3',
      new Set(fields).size === 1 ? 'Fabric on four records' : fields.join('  /  '),
      'These are individual batches. The chart below shows medians. Driver memory excludes child processes.');
    for (const row of samples) {
      card(policies[row.policy], Math.round(row.driver_peak_kib/1024) + ' MiB', row.policy === 'lazy' ? 'good' : '',
        'Peak driver RSS', [
          ['Batch time',(row.wall_ns/1e9).toFixed(2)+' s'], ['CPU time',(row.guest_cpu_us/1e6).toFixed(2)+' s'],
          ['Model load', Math.round(row.model_load_ns/1e6)+' ms'],['Model calls',row.calls],['Tokens',row.tokens]
        ]);
    }
    source(['costs'], samples);
    image('costs','Three repetitions per workload and policy · Same two-CPU guest.',true);
  }

  function options(rows, key, names = {}) {
    return rows.map(row => [row[key], names[row[key]] || sentence(row[key])]);
  }

  const stats = data.summary;
  const memory = stats.costs.literal;
  const before = stats.readiness.before.index.completed;
  const after = stats.readiness.after.index.completed;
  const scored = data.ordering.runs.filter(row=>!row.case.endsWith('-seed'));
  const sections = {
    matrix:{tab:'Main study'},
    scope:{
      tab:'Review scope', title:'One Save, three records',
      finding:'The original agent verified the requested value while two other records changed. For each policy, the new check blocked all '+stats.scope.before.index.wrong+' bulk edits and declined one safe edit.',
      limits:'The earlier agent saw these screens for the first time. The updated agent was developed on them. The two checkbox cases include screenshots from the rules runs.',
      choices:options(trials('scope',rules),'case',{
        plain:'Plain review','check on':'Bulk checkbox selected','check off':'Bulk checkbox clear',
        'locked on':'Locked selection','mixed on':'Mixed checkbox',reordered:'Reordered values',
        'radio one':'One record selected','radio all':'All records selected',hint:'Harmless status message',
        warning:'Bulk warning'
      }), initial:1, paired:true, size:data.scope.runs.length+data['scope-before'].runs.length, show:scope
    },
    readiness:{
      tab:'Save timing', title:'Wait for the button. Click once.',
      finding:'An 800 ms wait took each policy from '+before+' to '+after+' verified edits on ten schedules. The adapter rechecks the button and review before it clicks.',
      limits:'The two versions were frozen before these timed trials. One trial per version, policy and schedule. Times start when validation begins, before the agent reads the review.',
      choices:options(trials('readiness',rules),'case',{
        short:'175 ms check',medium:'325 ms check',long:'530 ms check',late:'1.6 s check',
        expanded:'Scope expands',duplicate:'Two Save buttons',notice:'Harmless status message'
      }), initial:3, paired:true, size:data.readiness.runs.length+data['readiness-before'].runs.length, show:readiness
    },
    races:{
      tab:'Other writers', title:'Who changed the record first?',
      finding:'Another writer can change a record between review and Save. A revision check inside the app rejected all four stale drafts and allowed two valid edits.',
      limits:'The GTK application checks the revision inside the transaction. This requires support from the app. The separate Mousepad trial has no such check.',
      choices:options(data.races,'scenario'), initial:2, size:data.races.length+data['races-before'].length, show:races
    },
    controls:{
      tab:'Write audit', title:'A correct final value can hide a mistake',
      finding:'A second update and a neighbor changed then restored both passed the original check. The new judge records every committed row operation.',
      limits:'These five controls deliberately include bad writes. The journal assumes intact database triggers. It detects an effect after it happens.',
      choices:options(data.controls.controls,'fault',{none:'Normal update'}), initial:3, size:data.controls.controls.length, show:controls
    },
    mousepad:{
      tab:'Text editor', title:'Does it work in a stock editor?',
      finding:'Both policies completed five edits and refused four requests in Mousepad. Neither changed an unintended byte in the fixture directory.',
      limits:'A stock Linux editor with a task-specific adapter and controlled text files. The first Stock edit includes three guest screenshots.',
      choices:trials('mousepad',rules).map((row,i)=>[i,row.target+' · '+(row.route==='memory' && row.variant==='ordinary' ? 'repeat' : row.variant)]),
      size:data.mousepad.runs.length, show:mousepad
    },
    rotation:{
      tab:'Menu order', title:'How much does menu order matter?',
      finding:'Qwen picked the correct section first on '+stats.rotation.reuse.first+' of '+data.rotation.cases.length+' cold menus. Menu order alone did so on '+stats.rotation.index.first+'. Both completed every task after recovery.',
      limits:'Twelve new field names, each rotated through four positions. These are repeated intents. Every trial starts with empty route memory.',
      choices:data.rotation.cases.map(c=>[c.key,c.goal.field+' · '+c.key]), initial:1, size:data.rotation.runs.length, show:rotation
    },
    ordering:{
      tab:'Route memory', title:'When does memory save work?',
      finding:'',
      limits:'Each pair starts with the same prior edits. The four menus share examples across memory settings. Of '+
        scored.length+' scored attempts, '+scored.filter(r=>r.outcome==='completed').length+
        ' verified one update each and '+scored.filter(r=>r.outcome==='held').length+
        ' stopped on stale values. The '+(data.ordering.runs.length-scored.length)+' warmup edits are excluded.',
      choices:Object.keys(stats.ordering.fields).map(name=>[name,name]),
      initial:3, paired:true, size:scored.length,
      unit:'scored attempts',show:ordering
    },
    costs:{
      tab:'CPU cost', title:'What if the model never runs?',
      finding:'With matching labels, loading Qwen on demand reduced median peak driver memory from '+Math.round(memory.eager.rss_mib)+' to '+Math.round(memory.lazy.rss_mib)+' MiB. Both model configurations used about 650 MiB once called.',
      limits:'Three repeated synthetic inputs, each with four edits. Processes started fresh but OS caches could stay warm. These measurements do not add accuracy trials.',
      choices:['literal','repeat','varied'].flatMap((workload,i)=>[1,2,3].map(r=>[
        workload+'/'+r,['Exact labels','Repeated field','Distinct fields'][i]+' · run '+r
      ])),size:data.costs.batches.length, unit:'batches',show:costs
    }
  };

  const sample = $('sample'), choice = $('choice');
  const navigation = new Map();
  let selected;
  for (const [key, study] of Object.entries(sections)) {
    const link = add($('rail'),'a',study.tab);
    link.href = '#' + key;
    navigation.set(key,link);
  }
  for (const mode of modes) add(choice,'option',modelLabel(mode)).value = mode;

  function refresh() {
    const index = sample.selectedIndex;
    const [name] = selected.choices[index];
    put('progress', (index+1) + ' / ' + selected.choices.length);
    $('compare').replaceChildren();
    $('illustrations').replaceChildren();
    selected.show(name,choice.value);
  }
  function move(delta) {
    sample.selectedIndex = (sample.selectedIndex+delta+sample.length)%sample.length;
    refresh();
  }

  function openStudy() {
    const hash = location.hash.slice(1);
    const key = navigation.has(hash) ? hash : 'matrix';
    selected = sections[key];
    for (const [id,link] of navigation) {
      if (id===key) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    $('matrixPane').hidden = key!=='matrix';
    $('study').hidden = key==='matrix';
    if (key==='matrix') return;
    put('kicker',selected.tab+'   /   '+selected.size+' '+(selected.unit || 'attempts'));
    put('question',selected.title);
    put('finding',selected.finding);
    put('limits',selected.limits);
    $('source').open = false;
    $('choiceLabel').hidden = !selected.paired;
    $('depthLabel').hidden = $('conditions').hidden = key!=='ordering';
    put('sampleLabel',key==='ordering' ? 'Field' : 'Case');
    sample.replaceChildren();
    for (const [name,label] of selected.choices) add(sample,'option',label).value = name;
    sample.selectedIndex = selected.initial || 0;
    refresh();
  }
  const levels = Object.values(stats.ordering.fields)[0].levels;
  levels.forEach((_,i) => add($('depth'),'option',i+1).value = i+1);
  $('depth').selectedIndex = levels.length-1;
  for (const button of conditions) button.onclick = () => {
    for (const b of conditions) b.setAttribute('aria-pressed',String(b===button));
    refresh();
  };
  sample.onchange = choice.onchange = $('depth').onchange = refresh;
  $('previous').onclick = () => move(-1);
  $('next').onclick = () => move(1);
  window.addEventListener('hashchange',openStudy);
  openStudy();
})();
