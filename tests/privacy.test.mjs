import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { scanCommits, scanStaged, scanTextForLeaks, scanWorkingTree } from "../scripts/privacy/privacy-gate.mjs";

test("diagnostics report locations without token or password fragments", () => {
  const value = "Z9" + "abc".repeat(9);
  const token = "gh" + "p_" + value;
  const hits = scanTextForLeaks("sample", token + '\npassword = "' + value + '"', { machine: [] });
  assert.deepEqual(hits, ["sample:1: secret-like token", "sample:2: literal secret assignment"]);
});

test("Unicode and newline paths survive working tree, index and merge scans", t => {
  const root = mkdtempSync(join(tmpdir(), "privacy-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();
  git("init", "-q");
  git("config", "user.name", "Fixture");
  git("config", "user.email", "fixture@example.com");
  const tree = () => git("write-tree");
  const left = git("commit-tree", tree(), "-m", "left");
  const right = git("commit-tree", tree(), "-m", "right");
  const name = process.platform === "win32" ? "héllo.txt" : "héllo\nworld.txt";
  writeFileSync(join(root, name), "fixture-marker");
  const options = { blocklist: ["fixture-marker"], allowedAuthors: [] };
  const check = result => assert.equal(result.hits.filter(h => h.includes("blocklist")).length, 1);
  check(scanWorkingTree(root, options));
  git("add", "--", name);
  check(scanStaged(root, options));
  const merge = git("commit-tree", tree(), "-p", left, "-p", right, "-m", "merge");
  check(scanCommits(root, [merge], options));
});

test("directory symlinks in working tree are scanned by link target without EISDIR", t => {
  const root = mkdtempSync(join(tmpdir(), "privacy-sym-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();
  git("init", "-q");
  mkdirSync(join(root, ".agents", "skills"), { recursive: true });
  writeFileSync(join(root, ".agents", "skills", "SKILL.md"), "clean skill\n");
  mkdirSync(join(root, ".claude"), { recursive: true });
  symlinkSync("../.agents/skills", join(root, ".claude", "skills"));
  symlinkSync(join(root, ".agents", "skills"), join(root, ".claude", "skills-abs"));
  const result = scanWorkingTree(root, { blocklist: [] });
  assert.equal(result.hits.length, 0);
});
