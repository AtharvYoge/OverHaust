export function cookiesAreSecure() {
  return (process.env.SITE_URL || "").startsWith("https://");
}
