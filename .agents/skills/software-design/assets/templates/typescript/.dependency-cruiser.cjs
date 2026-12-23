/**
 * 4-layer rule (contract section 10): src/domain imports no other layer; src/application imports only
 * src/domain; src/infrastructure and src/interfaces may import application, domain and each other
 * (adapters may import each other). Edit the paths to match the repo.
 */
module.exports = {
  forbidden: [
    {
      name: "no-circular",
      severity: "error",
      from: {},
      to: { circular: true },
    },
    {
      name: "domain-not-to-outer-layers",
      severity: "error",
      comment:
        "The domain imports nothing from application, infrastructure or interfaces.",
      from: { path: "^src/domain" },
      to: { path: "^src/(application|infrastructure|interfaces)" },
    },
    {
      name: "application-not-to-adapters",
      severity: "error",
      comment: "Application code depends on domain only, never on adapters.",
      from: { path: "^src/application" },
      to: { path: "^src/(infrastructure|interfaces)" },
    },
  ],
  options: {
    doNotFollow: { path: "node_modules" },
    tsConfig: { fileName: "tsconfig.json" },
  },
};
