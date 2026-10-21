export function allow(database, bucket, limit, windowMs, now = Date.now()) {
  const since = new Date(now - windowMs).toISOString();
  const old = new Date(now - 24 * 60 * 60 * 1000).toISOString();
  database.prepare("DELETE FROM rate_limits WHERE at < ?").run(old);
  const row = database
    .prepare("SELECT COUNT(*) AS n FROM rate_limits WHERE bucket = ? AND at >= ?")
    .get(bucket, since);
  if (row.n >= limit) return false;
  database
    .prepare("INSERT INTO rate_limits (bucket, at) VALUES (?, ?)")
    .run(bucket, new Date(now).toISOString());
  return true;
}
