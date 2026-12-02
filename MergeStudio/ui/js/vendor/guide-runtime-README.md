# Contextual onboarding runtime

Bundled locally; no CDN requests at runtime.

{
  "@floating-ui/dom": "1.8.0",
  "@floating-ui/core": "1.8.0",
  "@floating-ui/utils": "0.2.12",
  "motion": "14.9.0",
  "motion-dom": "14.9.0",
  "motion-utils": "14.7.0",
  "framer-motion": "14.9.0"
}

Entry: guide-runtime-entry.js. Build with esbuild 0.28.2: bundle=true, format=esm, target=chrome120, minify=true, legalComments=eof. Licenses are in guide-licenses/.
