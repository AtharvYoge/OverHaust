import type { MetadataRoute } from "next";

export default function sitemap(): MetadataRoute.Sitemap {
  const siteUrl = (process.env.SITE_URL || "http://localhost:3000").replace(/\/$/, "");
  const paths = ["", "/product", "/docs", "/beta", "/about", "/contact", "/privacy", "/terms", "/security"];
  return paths.map((path) => ({ url: `${siteUrl}${path || "/"}`, changeFrequency: "weekly", priority: path === "" ? 1 : 0.7 }));
}
