import coreWebVitals from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

const config = [
  { ignores: [".next/**", "node_modules/**", "next-env.d.ts"] },
  ...coreWebVitals,
  ...typescript,
  {
    rules: {
      "@typescript-eslint/no-explicit-any": "off",
      "@typescript-eslint/no-require-imports": "off",
      // Existing screens load data in effects on purpose
      "react-hooks/set-state-in-effect": "off",
      // The React Compiler is not used
      "react-hooks/preserve-manual-memoization": "off",
    },
  },
];

export default config;
