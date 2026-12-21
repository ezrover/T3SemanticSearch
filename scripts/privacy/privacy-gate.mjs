#!/usr/bin/env node
// In-depth line-by-line privacy, identity, and secret gate for commits, pushes, and repo audits.
// Zero personal strings live in this file; optional local blocklists are read from untracked paths only.
import { execFileSync } from "node:child_process";
import { chmodSync, existsSync, lstatSync, readFileSync, readlinkSync } from "node:fs";
import { homedir, hostname, userInfo } from "node:os";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { extractPdfText, UNDECODABLE } from "./pdf-text.mjs";

export { extractPdfText };

// Placeholder usernames allowed in generic documentation/test examples.
export const PLACEHOLDER_USERS = new Set(["you", "<you>", "<user>", "user", "example", "x", "ubuntu"]);

// Per-repository allow lists, tracked so every clone and CI agree.
const CONFIG_FILE = fileURLToPath(new URL("../../.privacy-gate.json", import.meta.url));
const CONFIG = existsSync(CONFIG_FILE) ? JSON.parse(readFileSync(CONFIG_FILE, "utf8")) : {};

// The owner's public or own repositories. Any other repository of this owner counts as private.
export const ALLOWED_GITHUB_REPOS = new Set((CONFIG.allowedRepos ?? []).map((r) => r.toLowerCase()));

// Email domains allowed in public commits, docs, and synthetic tests.
export const ALLOWED_EMAIL_DOMAINS = new Set([
  "users.noreply.github.com",
  "example.com",
  "example.org",
  "example.net",
  "test.invalid",
  "localhost",
]);

// Exact noreply addresses allowed in Co-Authored-By / committer trailers (non-noreply addresses on these domains stay blocked).
export const ALLOWED_EXACT_EMAILS = new Set([
  "noreply@anthropic.com",
  "noreply@github.com",
  ...(CONFIG.allowedEmails ?? []).map((e) => e.toLowerCase()),
]);

// Asset extensions that can follow `@2x.` or similar density suffixes (not email addresses).
const ASSET_TLDS = new Set(["png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "bmp", "css", "js", "mjs", "cjs", "ts", "tsx", "json", "map", "woff", "woff2", "ttf", "pdf"]);

// The public account that owns this repository: any other repository of its is private, linked or not.
const OWNER_SLUG_RE = /(?<![\w.@/-])ezrover\/[A-Za-z0-9_.-]+/gi;
const NAMED_PRIVATE_REPO_RE = /\bprivate\s+`[A-Za-z0-9_./-]+`\s+repo(?:sitory)?\b/gi;

// Account and host names too generic to identify anyone.
const GENERIC_IDENTITIES = new Set([...PLACEHOLDER_USERS, "admin", "administrator", "build", "dev", "ezrover", "git", "home", "localhost", "node", "root", "runner", "test", "vagrant"]);

/** This machine's account and host names, so every clone checks for its own without a tracked list. */
export function machineTerms(names = [userInfo().username, hostname().split(".")[0]]) {
  return [...new Set(names.map((n) => String(n ?? "").toLowerCase()))].filter((n) => n.length >= 3 && !GENERIC_IDENTITIES.has(n));
}

const asWord = (term) => new RegExp(`(?<![A-Za-z0-9])${term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![A-Za-z0-9])`, "i");

const SKIP_BINARY_EXT = /\.(png|jpe?g|gif|ico|webp|bmp|woff2?|ttf|otf|zip|gz|tar|tgz|mp3|mp4|wav|mov|webm|exe|dll|so|dylib)$/i;

const isSyntheticUuid = (id) => /^(?:([0-9a-f])\1{7}-|11111111-2222-3333-4444-555555555555$)/i.test(id);

export function isAllowedEmail(email) {
  const clean = String(email ?? "").trim().toLowerCase();
  if (ALLOWED_EXACT_EMAILS.has(clean)) return true;
  const at = clean.lastIndexOf("@");
  if (at <= 0 || at === clean.length - 1) return false;
  const domain = clean.slice(at + 1);
  return ALLOWED_EMAIL_DOMAINS.has(domain);
}

function readBlocklistFile(file) {
  if (!file || !existsSync(file)) return [];
  return readFileSync(file, "utf8")
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith("#"));
}

/** Load optional local-only personal blocklists (never tracked in git). */
export function loadLocalBlocklist(repoRoot, env = process.env) {
  const fromFiles = [
    join(repoRoot, ".git", "privacy-blocklist.txt"),
    join(repoRoot, ".privacy-blocklist.txt"),
    join(homedir(), ".config", "privacy-gate", "privacy-blocklist.txt"),
  ].flatMap(readBlocklistFile);
  const fromEnv = String(env.PRIVACY_GATE_BLOCKLIST ?? "")
    .split(/[,\r\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  return [...new Set([...fromFiles, ...fromEnv])];
}

/** Load optional allowed author/committer names from env or local git config (`privacyGate.allowedAuthors`). */
export function loadAllowedAuthors(repoRoot, env = process.env) {
  const rawEnv = String(env.PRIVACY_GATE_ALLOWED_AUTHORS ?? "").trim();
  let rawCfg = "";
  try {
    rawCfg = execFileSync("git", ["config", "--get-all", "privacyGate.allowedAuthors"], { cwd: repoRoot, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch { /* unset */ }
  return [...new Set(`${rawEnv}\n${rawCfg}`.split(/[,\r\n]+/).map((s) => s.trim()).filter(Boolean))];
}

const SECRET_TOKEN_RE = new RegExp(
  [
    "\\bsk-ant-[A-Za-z0-9_-]{12,}\\b",
    "\\bsk-proj-[A-Za-z0-9_-]{12,}\\b",
    "\\bsk-(?:live|test)_[A-Za-z0-9]{16,}\\b",
    "\\brk_(?:live|test)_[A-Za-z0-9]{16,}\\b",
    "\\bsk-[A-Za-z0-9]{24,}\\b",
    "\\bgithub_pat_[A-Za-z0-9_]{16,}\\b",
    "\\bgh[pousr]_[A-Za-z0-9]{20,}\\b",
    "\\bAIza[0-9A-Za-z_-]{30,}\\b",
    "\\b(?:AKIA|ASIA)[0-9A-Z]{16}\\b",
    "\\bxox[baprs]-[0-9A-Za-z-]{16,}\\b",
    "\\bSG\\.[A-Za-z0-9_-]{16,}\\.[A-Za-z0-9_-]{16,}\\b",
    "\\bnpm_[A-Za-z0-9]{20,}\\b",
    "\\bpypi-[A-Za-z0-9_-]{20,}\\b",
    "\\beyJ[A-Za-z0-9_-]{10,}\\.eyJ[A-Za-z0-9_-]{10,}\\.[A-Za-z0-9_-]{10,}\\b",
  ].join("|"),
  "g",
);

const PRIVATE_KEY_RE = new RegExp("-----BEGIN [A-Z0-9 ]*PRIVATE " + "KEY-----", "g");
const URL_CRED_RE = /\bhttps?:\/\/([A-Za-z0-9._%+-]+):([^/\s@]{4,})@([A-Za-z0-9.-]+)\b/g;
const LITERAL_SECRET_ASSIGN_RE = /\b(?:api[_-]?key|client[_-]?secret|access[_-]?token|refresh[_-]?token|auth[_-]?token|private[_-]?key|db[_-]?password|password|passwd)\b\s*[:=]\s*["']([^"'\s]{12,})["']/gi;
const PLACEHOLDER_SECRET_RE = /^(?:your[-_]|replace[-_]|example|dummy|fake|test|sample|placeholder|<[^>]+>|\$\{[^}]+\}|x{6,}|0{6,}|a{6,}|1{6,})/i;

/** In-depth line-by-line scan of text content for personal paths, emails, secrets, UUIDs, private IPs, and blocklist phrases. */
export function scanTextForLeaks(relPath, text, { blocklist = [], displayPath = relPath, machine = machineTerms() } = {}) {
  const hits = [];
  const words = machine.map(asWord);
  const shown = String(displayPath).replaceAll("\\", "/");
  const lines = String(text ?? "").split(/\r?\n/);
  const lowerBlock = blocklist.map((b) => ({ raw: b, lower: b.toLowerCase() })).filter((b) => b.lower.length >= 2);

  for (let idx = 0; idx < lines.length; idx++) {
    const line = lines[idx];
    const loc = `${shown}:${idx + 1}`;
    const lowerLine = line.toLowerCase();

    // Local-only personal blocklist (names, handles, private machine/project labels).
    for (const term of lowerBlock) {
      if (lowerLine.includes(term.lower)) {
        hits.push(`${loc}: matched local blocklist entry (len ${term.raw.length})`);
      }
    }

    if (words.some((re) => re.test(line))) hits.push(`${loc}: this machine's account or host name`);

    // Private repositories named without a link.
    for (const m of line.matchAll(OWNER_SLUG_RE)) {
      const slug = m[0].replace(/\.+$/, "").replace(/\.git$/i, "").toLowerCase();
      if (!ALLOWED_GITHUB_REPOS.has(slug)) hits.push(`${loc}: private repository name`);
    }
    for (const m of line.matchAll(NAMED_PRIVATE_REPO_RE)) hits.push(`${loc}: private repository name`);
    if (line.includes(UNDECODABLE)) hits.push(`${loc}: PDF text that cannot be decoded, so it cannot be checked`);

    // Personal or non-noreply email addresses.
    for (const m of line.matchAll(/\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b/g)) {
      const email = m[1];
      const tld = email.slice(email.lastIndexOf(".") + 1).toLowerCase();
      if (ASSET_TLDS.has(tld)) continue;
      if (!isAllowedEmail(email)) hits.push(`${loc}: non-noreply email`);
    }

    // Real user home paths on macOS, Linux, Windows, or WSL.
    for (const m of line.matchAll(/(?:(?<![A-Za-z0-9_-])\/Users\/|(?<![A-Za-z0-9_-])\/home\/|\/mnt\/[a-z]\/Users\/|[A-Za-z]:[/\\]Users[/\\])([^\s/"'\\`<>)\]}]+)/g)) {
      const user = m[1].toLowerCase();
      if (!PLACEHOLDER_USERS.has(user)) hits.push(`${loc}: user home path`);
    }

    // Non-C drive project/code root folders and file:/// non-C paths.
    for (const m of line.matchAll(/\b[D-Z]:[/\\](?:Projects|Repos|Code|Work|Dev|src)\b|file:\/\/\/[D-Z]:[/\\]/gi)) {
      hits.push(`${loc}: local drive project root`);
    }

    // Unallowlisted GitHub repository URLs (prevents leaking private repository names/PRs).
    for (const m of line.matchAll(/github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)/gi)) {
      const slug = m[1].replace(/\.git$/i, "").toLowerCase();
      if (slug.startsWith("ezrover/") && !ALLOWED_GITHUB_REPOS.has(slug)) hits.push(`${loc}: unallowlisted GitHub repo`);
    }

    // Real UUIDs (e.g. T3 project/environment/thread IDs) outside synthetic examples.
    for (const m of line.matchAll(/\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b/gi)) {
      if (!isSyntheticUuid(m[0])) hits.push(`${loc}: non-synthetic UUID`);
    }

    // Private LAN / CGNAT IPs (loopback 127.x is fine).
    for (const m of line.matchAll(/\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b/g)) {
      hits.push(`${loc}: private network IP`);
    }

    // Private key headers are always forbidden (never needed even in fixtures).
    PRIVATE_KEY_RE.lastIndex = 0;
    for (const m of line.matchAll(PRIVATE_KEY_RE)) {
      hits.push(`${loc}: private key header`);
    }

    // Secret-like tokens, URL credentials, and literal secret assignments (test fixtures build theirs from parts).
    SECRET_TOKEN_RE.lastIndex = 0;
    for (const m of line.matchAll(SECRET_TOKEN_RE)) {
      hits.push(`${loc}: secret-like token`);
    }
    URL_CRED_RE.lastIndex = 0;
    for (const m of line.matchAll(URL_CRED_RE)) {
      if (!PLACEHOLDER_USERS.has(m[1].toLowerCase()) && !PLACEHOLDER_SECRET_RE.test(m[2])) {
        hits.push(`${loc}: embedded URL credentials`);
      }
    }
    LITERAL_SECRET_ASSIGN_RE.lastIndex = 0;
    for (const m of line.matchAll(LITERAL_SECRET_ASSIGN_RE)) {
      const val = m[1];
      if (!PLACEHOLDER_SECRET_RE.test(val) && /[A-Za-z]/.test(val) && /[0-9_-]/.test(val)) {
        hits.push(`${loc}: literal secret assignment`);
      }
    }
  }
  return hits;
}

/** Validate commit author/committer name + email and scan commit message lines. */
export function scanCommitIdentity(
  { sha = "staged", authorName = "", authorEmail = "", committerName = "", committerEmail = "", subject = "", body = "" },
  { blocklist = [], allowedAuthors = [] } = {},
) {
  const hits = [];
  const label = `commit:${String(sha).slice(0, 12)}`;
  const lowerBlock = blocklist.map((b) => ({ raw: b, lower: b.toLowerCase() })).filter((b) => b.lower.length >= 2);
  const allowedSet = new Set(allowedAuthors.map((a) => a.toLowerCase()));

  for (const [role, name, email] of [
    ["author", authorName, authorEmail],
    ["committer", committerName, committerEmail],
  ]) {
    const cleanName = String(name ?? "").trim();
    const cleanEmail = String(email ?? "").trim();
    if (!cleanName) hits.push(`${label}: empty ${role} name`);
    if (!isAllowedEmail(cleanEmail)) {
      hits.push(`${label}: ${role} email must use a noreply or placeholder address`);
    }
    if (allowedSet.size > 0 && !allowedSet.has(cleanName.toLowerCase())) {
      hits.push(`${label}: ${role} name is not in allowed authors`);
    }
    const lowerName = cleanName.toLowerCase();
    const lowerEmail = cleanEmail.toLowerCase();
    for (const term of lowerBlock) {
      if (lowerName.includes(term.lower)) hits.push(`${label}: ${role} name matched local blocklist entry (len ${term.raw.length})`);
      if (lowerEmail.includes(term.lower)) hits.push(`${label}: ${role} email matched local blocklist entry (len ${term.raw.length})`);
    }
  }

  const message = [subject, body].filter(Boolean).join("\n");
  if (message) hits.push(...scanTextForLeaks(`${label}:message`, message, { blocklist }));
  return hits;
}

function parseGitIdent(ident) {
  const m = String(ident ?? "").trim().match(/^(.*)\s+<([^>]+)>\s+\d+\s+[+-]\d{4}$/);
  return m ? { name: m[1].trim(), email: m[2].trim() } : { name: "", email: "" };
}

function gitOut(repoRoot, args, { encoding = "utf8" } = {}) {
  return execFileSync("git", args, { cwd: repoRoot, encoding, maxBuffer: 64 * 1024 * 1024 });
}

// Git quotes names in line-oriented output. NUL is the only unambiguous separator.
function gitPaths(repoRoot, args) {
  return gitOut(repoRoot, [...args, "-z"]).split("\0").filter(Boolean);
}

function scanBuffer(relPath, buf, opts) {
  if (/\.pdf$/i.test(relPath)) return scanTextForLeaks(relPath, extractPdfText(buf), opts);
  if (SKIP_BINARY_EXT.test(relPath)) return [];
  // Skip arbitrary binary blobs containing NUL bytes.
  if (buf.subarray(0, 8192).includes(0)) return [];
  return scanTextForLeaks(relPath, buf.toString("utf8"), opts);
}

/** Scan a commit message file (used by commit-msg); git's own comment lines are not part of the message. */
export function scanMessage(repoRoot, file, opts = {}) {
  const blocklist = opts.blocklist ?? loadLocalBlocklist(repoRoot);
  const text = readFileSync(file, "utf8").split(/^# -+ >8 -+$/m)[0].split(/\r?\n/).filter((l) => !l.startsWith("#")).join("\n");
  return { hits: scanTextForLeaks("commit-message", text, { blocklist }) };
}

/** Scan current staged index blobs + upcoming commit identity (used by pre-commit). */
export function scanStaged(repoRoot, opts = {}) {
  const blocklist = opts.blocklist ?? loadLocalBlocklist(repoRoot);
  const allowedAuthors = opts.allowedAuthors ?? loadAllowedAuthors(repoRoot);
  const scanOpts = { blocklist, allowedAuthors };
  const hits = [];

  const author = parseGitIdent(gitOut(repoRoot, ["var", "GIT_AUTHOR_IDENT"]));
  const committer = parseGitIdent(gitOut(repoRoot, ["var", "GIT_COMMITTER_IDENT"]));
  hits.push(...scanCommitIdentity({
    sha: "staged",
    authorName: author.name,
    authorEmail: author.email,
    committerName: committer.name,
    committerEmail: committer.email,
  }, scanOpts));

  const files = gitPaths(repoRoot, ["diff", "--cached", "--name-only", "--diff-filter=ACMRT"]);
  for (const rel of files) {
    const buf = gitOut(repoRoot, ["cat-file", "blob", `:${rel}`], { encoding: null });
    hits.push(...scanBuffer(rel, buf, scanOpts));
  }
  return { filesScanned: files.length, hits };
}

/** Scan a commit list (`revArgs`, e.g. `["HEAD"]` or `["origin/main..HEAD"]`) — identity, message, and every touched file blob. */
export function scanCommits(repoRoot, revArgs, opts = {}) {
  const blocklist = opts.blocklist ?? loadLocalBlocklist(repoRoot);
  const allowedAuthors = opts.allowedAuthors ?? loadAllowedAuthors(repoRoot);
  const scanOpts = { blocklist, allowedAuthors };
  const shas = gitOut(repoRoot, ["rev-list", ...revArgs]).split(/\r?\n/).filter(Boolean);
  const hits = [];
  let filesScanned = 0;

  for (const sha of shas) {
    const meta = gitOut(repoRoot, ["show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce%x00%s%x00%b", sha]).split("\0");
    hits.push(...scanCommitIdentity({
      sha,
      authorName: meta[0] ?? "",
      authorEmail: meta[1] ?? "",
      committerName: meta[2] ?? "",
      committerEmail: meta[3] ?? "",
      subject: meta[4] ?? "",
      body: meta[5] ?? "",
    }, scanOpts));

    // Compare the merge result with each parent, including conflict resolutions.
    const files = new Set(gitOut(repoRoot, [
      "diff-tree", "-m", "--no-commit-id", "--name-only", "-z", "-r", "--root", "--diff-filter=ACMRT", sha,
    ]).split("\0").filter(Boolean));
    for (const rel of files) {
      filesScanned++;
      const buf = gitOut(repoRoot, ["cat-file", "blob", `${sha}:${rel}`], { encoding: null });
      hits.push(...scanBuffer(rel, buf, { ...scanOpts, displayPath: `${sha.slice(0, 8)}:${rel}` }));
    }
  }
  return { commitsScanned: shas.length, filesScanned, hits };
}

/** Scan all tracked + untracked non-ignored files in the working tree (including PDFs). */
export function scanWorkingTree(repoRoot, opts = {}) {
  const blocklist = opts.blocklist ?? loadLocalBlocklist(repoRoot);
  const scanOpts = { blocklist };
  const tracked = gitPaths(repoRoot, ["ls-files"]);
  const untracked = gitPaths(repoRoot, ["ls-files", "-o", "--exclude-standard"]);
  const files = [...new Set([...tracked, ...untracked])].filter((f) => existsSync(join(repoRoot, f)));
  const hits = [];
  for (const rel of files) {
    const full = join(repoRoot, rel);
    let buf;
    if (lstatSync(full).isSymbolicLink()) {
      const target = readlinkSync(full);
      const resolved = resolve(dirname(full), target);
      const rootAbs = resolve(repoRoot);
      const inside = resolved === rootAbs || resolved.startsWith(rootAbs + sep);
      const text = inside ? relative(dirname(full), resolved).replace(/\\/g, "/") : target;
      buf = Buffer.from(text, "utf8");
    } else {
      buf = readFileSync(full);
    }
    hits.push(...scanBuffer(rel, buf, scanOpts));
  }
  return { filesScanned: files.length, hits };
}

/** Parse pre-push stdin lines (`<local_ref> <local_sha> <remote_ref> <remote_sha>`) and scan every outgoing commit. */
export function scanPrePushInput(repoRoot, stdinText, opts = {}) {
  const ZERO = /^0+$/;
  const lines = String(stdinText ?? "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const revArgs = [];
  const refHits = [];
  for (const line of lines) {
    const [localRef, localSha, remoteRef, remoteSha] = line.split(/\s+/);
    if (!localSha || ZERO.test(localSha)) continue;
    // Only branches and tags leave this machine: T3 checkpoints and other internal refs hold unreviewed snapshots.
    if (localRef.startsWith("refs/t3/") || !/^refs\/(heads|tags)\//.test(remoteRef ?? "")) {
      refHits.push(`${remoteRef}: only branches and tags may be pushed`);
      continue;
    }
    if (gitOut(repoRoot, ["cat-file", "-t", localSha]).trim() === "tag") {
      const tag = gitOut(repoRoot, ["cat-file", "tag", localSha]);
      refHits.push(...scanTextForLeaks(remoteRef, tag, { blocklist: opts.blocklist ?? loadLocalBlocklist(repoRoot) }));
    }
    if (!remoteSha || ZERO.test(remoteSha)) revArgs.push(localSha);
    else revArgs.push(`${remoteSha}..${localSha}`);
  }
  if (revArgs.length === 0 && refHits.length === 0) {
    // Fallback if run manually without stdin: scan HEAD against upstream or all commits.
    try {
      gitOut(repoRoot, ["rev-parse", "--verify", "@{u}"]);
      revArgs.push("@{u}..HEAD");
    } catch {
      revArgs.push("HEAD");
    }
  }
  const scanned = revArgs.length ? scanCommits(repoRoot, revArgs, opts) : { commitsScanned: 0, filesScanned: 0, hits: [] };
  return { ...scanned, hits: [...refHits, ...scanned.hits] };
}

/** Configure repository git hooks to run `.githooks/pre-commit`, `commit-msg` and `pre-push`. */
export function installHooks(repoRoot) {
  gitOut(repoRoot, ["config", "core.hooksPath", ".githooks"]);
  for (const name of ["pre-commit", "commit-msg", "pre-push"]) {
    const p = join(repoRoot, ".githooks", name);
    if (existsSync(p)) {
      try { chmodSync(p, 0o755); } catch { /* ignore on Windows */ }
    }
  }
  return join(repoRoot, ".githooks");
}

function repoRootFromCwd(cwd = process.cwd()) {
  try { return gitOut(cwd, ["rev-parse", "--show-toplevel"]).trim(); }
  catch { return resolve(fileURLToPath(new URL("../..", import.meta.url))); }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const repoRoot = repoRootFromCwd();
  try {
    if (args.includes("--install-hooks")) {
      const dir = installHooks(repoRoot);
      console.log(`Privacy git hooks installed (core.hooksPath = .githooks -> ${dir})`);
      process.exit(0);
    }
    if (args.includes("--staged")) {
      const r = scanStaged(repoRoot);
      if (r.hits.length) {
        console.error(`PRIVACY GATE BLOCKED COMMIT (${r.hits.length} issue(s) across ${r.filesScanned} staged file(s)):\n- ${r.hits.join("\n- ")}`);
        process.exit(1);
      }
      console.log(`privacy-gate --staged: PASS (${r.filesScanned} staged file(s) + commit identity clean)`);
      process.exit(0);
    }
    if (args.includes("--message")) {
      const r = scanMessage(repoRoot, resolve(args[args.indexOf("--message") + 1]));
      if (r.hits.length) {
        console.error(`PRIVACY GATE BLOCKED COMMIT MESSAGE (${r.hits.length} issue(s)):\n- ${r.hits.join("\n- ")}`);
        process.exit(1);
      }
      process.exit(0);
    }
    if (args.includes("--push")) {
      const stdin = process.stdin.isTTY ? "" : readFileSync(0, "utf8");
      const r = scanPrePushInput(repoRoot, stdin);
      if (r.hits.length) {
        console.error(`PRIVACY GATE BLOCKED PUSH (${r.hits.length} issue(s) across ${r.commitsScanned} commit(s), ${r.filesScanned} file(s)):\n- ${r.hits.join("\n- ")}`);
        process.exit(1);
      }
      console.log(`privacy-gate --push: PASS (${r.commitsScanned} commit(s), ${r.filesScanned} file(s) clean)`);
      process.exit(0);
    }
    if (args.includes("--all-commits")) {
      const r = scanCommits(repoRoot, ["--exclude=refs/t3/*", "--all"]);
      if (r.hits.length) {
        console.error(`PRIVACY GATE FAILED (--all-commits, ${r.hits.length} issue(s) across ${r.commitsScanned} commit(s)):\n- ${r.hits.join("\n- ")}`);
        process.exit(1);
      }
      console.log(`privacy-gate --all-commits: PASS (${r.commitsScanned} commit(s), ${r.filesScanned} file(s) clean)`);
      process.exit(0);
    }
    // Default / --repo: scan working tree + current branch history (HEAD) + current git author/committer identity.
    // Internal T3 checkpoints (refs/t3/*) and unpushed local branches are excluded here; pre-push scans every outgoing commit.
    const tree = scanWorkingTree(repoRoot);
    const hist = scanCommits(repoRoot, ["HEAD"]);
    const author = parseGitIdent(gitOut(repoRoot, ["var", "GIT_AUTHOR_IDENT"]));
    const committer = parseGitIdent(gitOut(repoRoot, ["var", "GIT_COMMITTER_IDENT"]));
    const idHits = scanCommitIdentity({
      sha: "working-config",
      authorName: author.name,
      authorEmail: author.email,
      committerName: committer.name,
      committerEmail: committer.email,
    }, { blocklist: loadLocalBlocklist(repoRoot), allowedAuthors: loadAllowedAuthors(repoRoot) });
    const allHits = [...idHits, ...tree.hits, ...hist.hits];
    if (allHits.length) {
      console.error(`PRIVACY GATE FAILED (${allHits.length} issue(s)):\n- ${allHits.join("\n- ")}`);
      process.exit(1);
    }
    console.log(`privacy-gate --repo: PASS (${tree.filesScanned} tree file(s), ${hist.commitsScanned} commit(s) clean)`);
    process.exit(0);
  } catch (e) {
    console.error(`privacy-gate error: ${e.message}`);
    process.exit(1);
  }
}
