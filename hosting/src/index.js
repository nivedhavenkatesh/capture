// Feedback Capture share links: serves uploaded feedback docs at /d/<id> and keeps their comments.
// Docs live in KV (doc:<id> = the HTML, meta:<id> = small JSON); comments live in D1.
// Uploading, replacing and deleting a doc needs the UPLOAD_TOKEN secret; reading and commenting
// only needs the link (ids are long and random).

const DOC_ID = /^[A-Za-z0-9_-]{16,40}$/;
const COMMENT_ID = /^[A-Za-z0-9_-]{8,64}$/;
const MAX_DOC_BYTES = 24 * 1024 * 1024;
const MAX_COMMENTS_PER_DOC = 3000;

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } });
const fail = (status, error) => json({ error }, status);

function newId(bytes = 18) {
  const b = crypto.getRandomValues(new Uint8Array(bytes));
  return btoa(String.fromCharCode(...b)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

async function authorized(req, env) {
  const got = (req.headers.get('authorization') || '').replace(/^Bearer\s+/i, '');
  const want = env.UPLOAD_TOKEN || '';
  if (!want || got.length !== want.length) return false;
  const a = new TextEncoder().encode(got), b = new TextEncoder().encode(want);
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

async function readDoc(req) {
  const len = Number(req.headers.get('content-length') || 0);
  if (len > MAX_DOC_BYTES) return null;
  const html = await req.text();
  if (!html || html.length > MAX_DOC_BYTES || !/^\s*<!doctype html/i.test(html)) return null;
  const title = (html.match(/<title>([^<]*)<\/title>/i) || [])[1] || 'Feedback';
  return { html, title };
}

const row = r => ({
  id: r.id, cid: r.cid, label: r.label || '', parent: r.parent || undefined, author: r.author || '',
  text: r.text, at: r.at, resolved: r.resolved ? true : undefined, resolvedAt: r.resolved_at || undefined,
  resolvedBy: r.resolved_by || undefined,
});

const clip = (s, n) => (typeof s === 'string' ? s.trim().slice(0, n) : '');

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const path = url.pathname, method = req.method;
    let m;

    if (path === '/' || path === '/favicon.ico') return new Response('Feedback Capture', { status: path === '/' ? 200 : 404 });

    // ---- view a doc
    if ((m = path.match(/^\/d\/([^/]+)\/?$/)) && method === 'GET') {
      if (!DOC_ID.test(m[1])) return new Response('Not found', { status: 404 });
      const html = await env.DOCS.get('doc:' + m[1]);
      if (!html) return new Response('This feedback doc was deleted or the link is wrong.', { status: 404 });
      return new Response(html, {
        headers: {
          'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
          'x-robots-tag': 'noindex, nofollow', 'referrer-policy': 'no-referrer', 'x-frame-options': 'DENY',
          'x-content-type-options': 'nosniff',
        },
      });
    }

    // ---- upload / replace / delete (owner only)
    if (path === '/api/docs' && method === 'POST') {
      if (!(await authorized(req, env))) return fail(401, 'unauthorized');
      const doc = await readDoc(req);
      if (!doc) return fail(400, 'expected an HTML document under 24 MB');
      const id = newId();
      const meta = { title: doc.title, createdAt: new Date().toISOString(), updatedAt: new Date().toISOString() };
      await env.DOCS.put('doc:' + id, doc.html);
      await env.DOCS.put('meta:' + id, JSON.stringify(meta));
      return json({ id, url: `${url.origin}/d/${id}` }, 201);
    }
    if ((m = path.match(/^\/api\/docs\/([^/]+)$/)) && (method === 'PUT' || method === 'DELETE')) {
      if (!(await authorized(req, env))) return fail(401, 'unauthorized');
      const id = m[1];
      if (!DOC_ID.test(id)) return fail(404, 'not found');
      const metaRaw = await env.DOCS.get('meta:' + id);
      if (!metaRaw) return fail(404, 'not found');
      if (method === 'DELETE') {
        await env.DOCS.delete('doc:' + id);
        await env.DOCS.delete('meta:' + id);
        await env.DB.prepare('DELETE FROM comments WHERE doc = ?').bind(id).run();
        return json({ deleted: id });
      }
      const doc = await readDoc(req);
      if (!doc) return fail(400, 'expected an HTML document under 24 MB');
      const meta = { ...JSON.parse(metaRaw), title: doc.title, updatedAt: new Date().toISOString() };
      await env.DOCS.put('doc:' + id, doc.html);
      await env.DOCS.put('meta:' + id, JSON.stringify(meta));
      return json({ id, url: `${url.origin}/d/${id}` });
    }

    // ---- comments (anyone with the link)
    if ((m = path.match(/^\/api\/docs\/([^/]+)\/comments(?:\/([^/]+))?$/))) {
      const [, doc, cidParam] = m;
      if (!DOC_ID.test(doc) || !(await env.DOCS.get('meta:' + doc))) return fail(404, 'not found');
      const db = env.DB;

      if (method === 'GET' && !cidParam) {
        const { results } = await db.prepare('SELECT * FROM comments WHERE doc = ? ORDER BY at').bind(doc).all();
        return json({ comments: results.map(row) });
      }
      if (method === 'POST' && !cidParam) {
        const b = await req.json().catch(() => null);
        if (!b) return fail(400, 'bad json');
        const text = clip(b.text, 5000), cid = clip(b.cid, 120);
        if (!text || !cid) return fail(400, 'text and cid are required');
        const id = COMMENT_ID.test(b.id || '') ? b.id : newId(12);
        const parent = COMMENT_ID.test(b.parent || '') ? b.parent : null;
        const { n } = await db.prepare('SELECT COUNT(*) AS n FROM comments WHERE doc = ?').bind(doc).first();
        if (n >= MAX_COMMENTS_PER_DOC) return fail(429, 'too many comments on this doc');
        if (parent) {
          const p = await db.prepare('SELECT id FROM comments WHERE id = ? AND doc = ? AND parent IS NULL').bind(parent, doc).first();
          if (!p) return fail(400, 'reply target not found');
        }
        const at = new Date().toISOString();
        try {
          await db.prepare('INSERT INTO comments (id, doc, cid, label, parent, author, text, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)')
            .bind(id, doc, cid, clip(b.label, 120), parent, clip(b.author, 60), text, at).run();
        } catch (e) {
          return fail(409, 'comment id already exists');
        }
        return json({ comment: row({ id, cid, label: clip(b.label, 120), parent, author: clip(b.author, 60), text, at }) }, 201);
      }
      if (method === 'PATCH' && cidParam) {
        const b = await req.json().catch(() => null);
        if (!b || typeof b.resolved !== 'boolean') return fail(400, 'expected {resolved: true|false}');
        const r = await db.prepare('UPDATE comments SET resolved = ?, resolved_at = ?, resolved_by = ? WHERE id = ? AND doc = ? AND parent IS NULL')
          .bind(b.resolved ? 1 : 0, b.resolved ? new Date().toISOString() : null, b.resolved ? clip(b.by, 60) : null, cidParam, doc).run();
        if (!r.meta.changes) return fail(404, 'comment not found');
        const c = await db.prepare('SELECT * FROM comments WHERE id = ?').bind(cidParam).first();
        return json({ comment: row(c) });
      }
      if (method === 'DELETE' && cidParam) {
        await db.prepare('DELETE FROM comments WHERE doc = ? AND (id = ? OR parent = ?)').bind(doc, cidParam, cidParam).run();
        return json({ deleted: cidParam });
      }
      return fail(405, 'method not allowed');
    }

    return new Response('Not found', { status: 404 });
  },
};
