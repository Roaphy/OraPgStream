async function getJSON(url) {
  const r = await fetch(url);
  return r.json();
}

async function postJSON(url) {
  const r = await fetch(url, { method: 'POST' });
  return r.json();
}

function show(id, data) {
  document.getElementById(id).textContent = JSON.stringify(data, null, 2);
}

document.getElementById('health').addEventListener('click', async () => {
  show('healthOut', await getJSON('/api/health'));
});

document.getElementById('status').addEventListener('click', async () => {
  show('statusOut', await getJSON('/api/status'));
});

document.getElementById('svcState').addEventListener('click', async () => {
  show('svcOut', await getJSON('/api/service'));
});

for (const action of ['start', 'stop', 'restart']) {
  document.getElementById('svc' + action[0].toUpperCase() + action.slice(1))
    .addEventListener('click', async () => {
      show('svcOut', await postJSON('/api/service/' + action));
    });
}