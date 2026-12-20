import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/react";

// CI runs every test file at once on a few cores, and a file's first test also pays for rendering a page cold: the
// Explorer's first render took about 0.8 s here and passed the default 1 s wait on CI.
configure({ asyncUtilTimeout: 3000 });
