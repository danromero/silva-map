/* Runs cloud/test/shared/task-rules.json against the hosted map checks' stand-in (scripts/hosted-map/stand-in.cjs), for
   scripts/test_shared_rules.py. Writes, for each scenario, each step's answer and what an assigner reads after it, then what
   each person in its views reads at the end. */
const fs = require('node:fs'), path = require('node:path');
const { pushWork, pullWork, reset, state: { work } } = require('./hosted-map/stand-in.cjs');

const { people, scenarios } = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../cloud/test/shared/task-rules.json'), 'utf8'));
const roles = Object.entries(people).map(([email, role]) => ({ email, name: email.split('@')[0], role }));
const as = (email) => { work.me = { email, role: people[email] ?? 'guest' }; };
const assigner = roles.find((person) => person.role === 'assigner').email;
// A copy, since the stand-in hands out its own records and later steps change them.
const read = (email) => { as(email); return JSON.parse(JSON.stringify(pullWork(0))); };

const out = scenarios.map((scenario) => {
  reset();
  work.people = roles;
  const steps = scenario.steps.map((step) => {
    as(step.as);
    const answer = pushWork(JSON.parse(JSON.stringify({ changes: step.changes })));
    return { http: answer.status, statuses: answer.results?.map((r) => r.status) ?? null, seen: read(assigner) };
  });
  const views = Object.fromEntries(Object.keys(scenario.views ?? {}).map((email) => [email, read(email)]));
  return { name: scenario.name, steps, views };
});
process.stdout.write(JSON.stringify(out));
