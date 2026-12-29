document.getElementById('health').addEventListener('click', async () => {
  const r = await fetch('/api/health');
  const data = await r.json();
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
});
