/**
 * Aceros AZA · Demo web sobre Cloudflare D1
 * CRUD de lotes + lectura de inspecciones y KPIs.
 * El binding D1 debe llamarse DB.
 */

const PAGE = String.raw`<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Aceros AZA · Demo D1</title>
<style>
  :root{--steel:#0f172a;--panel:#16213a;--line:#24314d;--txt:#e6edf7;--mut:#93a4c3;--acc:#38bdf8;--ok:#22c55e;--warn:#f59e0b;--bad:#ef4444}
  *{box-sizing:border-box}
  body{margin:0;font-family:system-ui,Segoe UI,Roboto,sans-serif;background:radial-gradient(1200px 600px at 10% -10%,#1e3a5f33,transparent),var(--steel);color:var(--txt)}
  header{padding:28px 22px 10px;border-bottom:1px solid var(--line)}
  header .wrap{max-width:1100px;margin:0 auto;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
  .logo{width:42px;height:42px;border-radius:10px;background:linear-gradient(135deg,var(--acc),#6366f1);display:grid;place-items:center;font-weight:800;color:#04121f}
  h1{font-size:1.25rem;margin:0}
  header p{margin:2px 0 0;color:var(--mut);font-size:.85rem}
  main{max-width:1100px;margin:0 auto;padding:22px}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:20px}
  .kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px}
  .kpi b{display:block;font-size:1.6rem}
  .kpi span{color:var(--mut);font-size:.8rem;text-transform:uppercase;letter-spacing:.06em}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:20px}
  .card h2{margin:0 0 12px;font-size:1rem;letter-spacing:.02em}
  table{width:100%;border-collapse:collapse;font-size:.9rem}
  th,td{padding:9px 8px;text-align:left;border-bottom:1px solid var(--line);vertical-align:middle}
  th{color:var(--mut);font-weight:600;font-size:.78rem;text-transform:uppercase;letter-spacing:.05em}
  tr:last-child td{border-bottom:0}
  input,select{background:#0d1626;color:var(--txt);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font:inherit}
  input:focus,select:focus{outline:2px solid var(--acc);outline-offset:1px}
  button{cursor:pointer;border:0;border-radius:8px;padding:8px 13px;font:inherit;font-weight:600}
  .primary{background:var(--acc);color:#04121f}
  .ghost{background:#22304d;color:var(--txt)}
  .danger{background:#3a1520;color:#fca5a5}
  .row{display:flex;gap:8px;flex-wrap:wrap}
  .msg{min-height:20px;font-size:.85rem;margin-top:10px}
  .msg.ok{color:var(--ok)} .msg.err{color:#fca5a5}
  .badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.75rem;font-weight:700}
  .a{background:#052e1a;color:#6ee7a8}.r{background:#3a0d12;color:#fca5a5}.v{background:#3a2a06;color:#fcd34d}
  .muted{color:var(--mut)}
  .bar{display:flex;gap:10px;align-items:flex-end;height:90px;margin-top:6px}
  .bar div{flex:1;background:linear-gradient(180deg,var(--acc),#6366f1);border-radius:6px 6px 0 0;min-height:3px;position:relative}
  .bar span{position:absolute;top:-18px;left:0;right:0;text-align:center;font-size:.72rem;color:var(--mut)}
  footer{color:var(--mut);font-size:.78rem;text-align:center;padding:10px 20px 30px}
</style>
</head>
<body>
<header><div class="wrap">
  <div class="logo">AZA</div>
  <div><h1>Aceros AZA · Trazabilidad</h1><p>Demostración con base de datos en Cloudflare D1</p></div>
</div></header>
<main>
  <section class="kpis" id="kpis"></section>

  <section class="card">
    <h2>Gestión de lotes (CRUD)</h2>
    <div class="row">
      <input id="code" placeholder="Código (ej. L-04)" maxlength="24">
      <input id="product" placeholder="Producto" maxlength="120">
      <button class="primary" onclick="createLot()">Crear lote</button>
    </div>
    <div class="msg" id="msg"></div>
    <table>
      <thead><tr><th>ID</th><th>Código</th><th>Producto</th><th>Batches</th><th></th></tr></thead>
      <tbody id="lots"></tbody>
    </table>
  </section>

  <section class="card">
    <h2>Inspecciones recientes</h2>
    <table>
      <thead><tr><th>ID</th><th>Externo</th><th>Fecha</th><th>Receta</th><th>Lote</th><th>Ángulo</th><th>Estado</th></tr></thead>
      <tbody id="insp"></tbody>
    </table>
  </section>

  <section class="card">
    <h2>Distribución por estado</h2>
    <div class="bar" id="chart"></div>
  </section>
</main>
<footer>Datos de demostración · Cloudflare D1 · {{FECHA}}</footer>
<script>
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const badge = (s) => s === 'accepted' ? '<span class="badge a">Aceptada</span>' : s === 'rejected' ? '<span class="badge r">Rechazada</span>' : '<span class="badge v">Revisión</span>';
function msg(text, ok=true){ const el=$('msg'); el.textContent=text; el.className='msg '+(ok?'ok':'err'); }
async function api(path, opts={}) {
  const r = await fetch(path, {headers:{'content-type':'application/json'}, ...opts});
  const data = await r.json().catch(()=>({}));
  if (!r.ok) throw new Error(data.error || ('HTTP '+r.status));
  return data;
}
async function load(){
  try{
    const [stats, lots, insp] = await Promise.all([api('/api/stats'), api('/api/lots'), api('/api/inspections?limit=15')]);
    $('kpis').innerHTML = [
      ['Inspecciones', stats.total], ['Aceptadas', stats.accepted], ['Rechazadas', stats.rejected], ['En revisión', stats.review], ['Lotes', stats.lots]
    ].map(([k,v]) => '<div class="kpi"><b>'+v+'</b><span>'+k+'</span></div>').join('');
    $('lots').innerHTML = lots.items.length ? lots.items.map(l =>
      '<tr><td>'+l.id+'</td><td><b>'+esc(l.code)+'</b></td>'+
      '<td><input value="'+esc(l.product)+'" id="p'+l.id+'" maxlength="120"></td>'+
      '<td>'+l.batches+'</td>'+
      '<td class="row"><button class="ghost" onclick="updateLot('+l.id+')">Guardar</button>'+
      '<button class="danger" onclick="deleteLot('+l.id+')">Eliminar</button></td></tr>').join('')
      : '<tr><td colspan="5" class="muted">Sin lotes. Crea el primero arriba.</td></tr>';
    $('insp').innerHTML = insp.items.length ? insp.items.map(i =>
      '<tr><td>'+i.id+'</td><td>'+esc(i.external_id)+'</td><td>'+esc(i.inspected_at)+'</td>'+
      '<td>'+esc(i.recipe||'—')+'</td><td>'+esc(i.lot||'—')+'</td><td>'+esc(i.measured_angle)+'°</td>'+
      '<td>'+badge(i.status)+'</td></tr>').join('')
      : '<tr><td colspan="7" class="muted">Sin inspecciones.</td></tr>';
    const max = Math.max(stats.accepted, stats.rejected, stats.review, 1);
    $('chart').innerHTML = [['Aceptadas',stats.accepted,'a'],['Rechazadas',stats.rejected,'r'],['Revisión',stats.review,'v']]
      .map(([n,v]) => '<div style="height:'+Math.max(3, Math.round(v/max*100))+'%"><span>'+n+': '+v+'</span></div>').join('');
  }catch(e){ msg('No se pudo cargar: '+e.message, false); }
}
async function createLot(){
  const code=$('code').value.trim(), product=$('product').value.trim();
  try{ await api('/api/lots',{method:'POST',body:JSON.stringify({code,product})}); $('code').value=''; $('product').value=''; msg('Lote creado.'); load(); }
  catch(e){ msg(e.message, false); }
}
async function updateLot(id){
  const product=$('p'+id).value.trim();
  try{ await api('/api/lots/'+id,{method:'PUT',body:JSON.stringify({product})}); msg('Lote '+id+' actualizado.'); load(); }
  catch(e){ msg(e.message, false); }
}
async function deleteLot(id){
  if(!confirm('¿Eliminar el lote '+id+'?')) return;
  try{ await api('/api/lots/'+id,{method:'DELETE'}); msg('Lote '+id+' eliminado.'); load(); }
  catch(e){ msg(e.message, false); }
}
load();
</script>
</body></html>`;

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
});

const CODE_RE = /^[A-Za-z0-9_-]{3,24}$/;

async function stats(env) {
  const total = await env.DB.prepare("SELECT COUNT(*) AS n FROM inspections").first();
  const lots = await env.DB.prepare("SELECT COUNT(*) AS n FROM lots").first();
  const rows = await env.DB.prepare("SELECT status, COUNT(*) AS n FROM inspections GROUP BY status").all();
  const by = Object.fromEntries((rows.results || []).map((r) => [r.status, r.n]));
  return {
    total: total?.n || 0,
    lots: lots?.n || 0,
    accepted: by.accepted || 0,
    rejected: by.rejected || 0,
    review: by.review || 0,
  };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/" || path === "/index.html") {
      return new Response(PAGE.replace("{{FECHA}}", new Date().toISOString().slice(0, 10)), {
        headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
      });
    }

    if (path === "/api/health") {
      await env.DB.prepare("SELECT 1").first();
      return json({ status: "ok", database: "ok" });
    }

    if (path === "/api/stats" && request.method === "GET") {
      return json(await stats(env));
    }

    if (path === "/api/lots") {
      if (request.method === "GET") {
        const rows = await env.DB.prepare(
          "SELECT l.id, l.code, l.product, l.created_at, " +
          "(SELECT COUNT(*) FROM batches b WHERE b.lot_id = l.id) AS batches " +
          "FROM lots l ORDER BY l.id DESC LIMIT 200"
        ).all();
        return json({ items: rows.results || [] });
      }
      if (request.method === "POST") {
        let body;
        try { body = await request.json(); } catch { return json({ error: "JSON inválido" }, 400); }
        const code = String(body.code || "").trim();
        const product = String(body.product || "").trim().slice(0, 120);
        if (!CODE_RE.test(code)) return json({ error: "Código inválido: 3-24 letras, números, guion o guion bajo." }, 400);
        try {
          const row = await env.DB.prepare(
            "INSERT INTO lots(code, product) VALUES(?, ?) RETURNING id, code, product"
          ).bind(code, product).first();
          return json(row, 201);
        } catch (error) {
          return json({ error: "No se pudo crear (¿código duplicado?): " + error.message }, 409);
        }
      }
    }

    const match = path.match(/^\/api\/lots\/(\d+)$/);
    if (match) {
      const id = Number(match[1]);
      if (request.method === "PUT") {
        let body;
        try { body = await request.json(); } catch { return json({ error: "JSON inválido" }, 400); }
        const product = String(body.product || "").trim().slice(0, 120);
        const row = await env.DB.prepare(
          "UPDATE lots SET product = ? WHERE id = ? RETURNING id, code, product"
        ).bind(product, id).first();
        return row ? json(row) : json({ error: "Lote no encontrado" }, 404);
      }
      if (request.method === "DELETE") {
        const row = await env.DB.prepare("DELETE FROM lots WHERE id = ? RETURNING id").bind(id).first();
        return row ? json({ deleted: row.id }) : json({ error: "Lote no encontrado" }, 404);
      }
    }

    if (path === "/api/inspections" && request.method === "GET") {
      const limit = Math.min(Math.max(Number(url.searchParams.get("limit")) || 15, 1), 100);
      const rows = await env.DB.prepare(
        "SELECT i.id, i.external_id, i.inspected_at, i.measured_angle, i.status, " +
        "r.name AS recipe, l.code AS lot " +
        "FROM inspections i " +
        "LEFT JOIN recipes r ON r.id = i.recipe_id " +
        "LEFT JOIN lots l ON l.id = i.lot_id " +
        "ORDER BY i.id DESC LIMIT ?"
      ).bind(limit).all();
      return json({ items: rows.results || [] });
    }

    return json({ error: "Ruta no encontrada" }, 404);
  },
};
