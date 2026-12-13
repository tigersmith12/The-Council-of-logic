#!/usr/bin/env node
/**
 * Version-line, working-branch, PR-title, and release-tag checks.
 * Uses only Node's built-in modules. The version-line branch is the PR base;
 * workspace/Arena branches hold unapproved changes until the owner approves.
 */
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

export const WORK_TYPES = ['feat', 'fix', 'perf', 'refactor', 'docs', 'test', 'build', 'chore', 'exp', 'release'];
export const PR_TYPES = [...WORK_TYPES];
export const TRUNK_BRANCHES = new Set(['main', 'master']);

const SEMVER_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
const DISPLAY_VERSION_RE = /^v(0|[1-9]\d*)\.(\d{2,})\.(\d{3})$/;
const VERSION_LINE_RE = /^v(0|[1-9]\d*)\.(\d{2,})$/;
const WORK_BRANCH_RE = new RegExp(
  `^(${WORK_TYPES.join('|')})\\/v(0|[1-9]\\d*)\\.(\\d{2,})\\.(xxx|\\d{3})-([a-z0-9]+(?:-[a-z0-9]+)*)$`
);
const ARENA_BRANCH_RE = /^arena\/[a-z0-9][a-z0-9._-]*$/i;
const PR_TITLE_RE = new RegExp(
  `^\\[v(0|[1-9]\\d*)\\.(\\d{2,})\\.(\\d{3})\\]\\s+(${PR_TYPES.join('|')}):\\s+(\\S.*)$`
);
const TAG_RE = /^v(0|[1-9]\d*)\.(\d{2,})\.(\d{3})$/;

function assertVersionParts(major, minor, patch) {
  for (const [name, value] of Object.entries({ major, minor, patch })) {
    if (!Number.isSafeInteger(Number(value)) || Number(value) < 0) {
      throw new RangeError(`${name} must be a non-negative safe integer`);
    }
  }
}

export function formatDisplayVersion(major, minor, patch) {
  assertVersionParts(major, minor, patch);
  return `${Number(major)}.${String(Number(minor)).padStart(2, '0')}.${String(Number(patch)).padStart(3, '0')}`;
}

export function formatLineVersion(major, minor) {
  assertVersionParts(major, minor, 0);
  return `v${Number(major)}.${String(Number(minor)).padStart(2, '0')}`;
}

export function parseAnyVersion(input) {
  const raw = String(input ?? '').trim();
  let match = raw.match(DISPLAY_VERSION_RE);
  if (match) {
    const major = Number(match[1]);
    const minor = Number(match[2]);
    if (match[2] !== String(minor).padStart(2, '0')) return null;
    const patch = Number(match[3]);
    return {
      major,
      minor,
      patch,
      semver: `${major}.${minor}.${patch}`,
      display: formatDisplayVersion(major, minor, patch),
      line: formatLineVersion(major, minor)
    };
  }

  match = raw.match(SEMVER_RE);
  if (!match) return null;
  const major = Number(match[1]);
  const minor = Number(match[2]);
  const patch = Number(match[3]);
  return {
    major,
    minor,
    patch,
    semver: `${major}.${minor}.${patch}`,
    display: formatDisplayVersion(major, minor, patch),
    line: formatLineVersion(major, minor)
  };
}

export function readRepoVersionInfo(rootDir = ROOT) {
  const packagePath = path.join(rootDir, 'package.json');
  if (!fs.existsSync(packagePath)) return { rawVersion: '', parsed: null };
  const pkg = JSON.parse(fs.readFileSync(packagePath, 'utf8'));
  const rawVersion = String(pkg.version ?? '').trim();
  return { rawVersion, parsed: parseAnyVersion(rawVersion) };
}

export function validateVersionSync(errors, rootDir = ROOT) {
  const packagePath = path.join(rootDir, 'package.json');
  if (!fs.existsSync(packagePath)) {
    errors.push('package.json is missing. Add a SemVer version or adapt this validator for your project.');
    return null;
  }

  let pkg;
  try {
    pkg = JSON.parse(fs.readFileSync(packagePath, 'utf8'));
  } catch (error) {
    errors.push(`package.json is not valid JSON: ${error.message}`);
    return null;
  }
  const rawVersion = String(pkg.version ?? '').trim();
  const parsed = parseAnyVersion(rawVersion);
  if (!parsed || rawVersion !== parsed.semver || parsed.patch < 1 || parsed.patch > 999) {
    errors.push(
      `package.json version "${rawVersion}" must be SemVer with a PR slot from 001 to 999 (for example, "0.1.1" = v0.01.001).`
    );
    return null;
  }

  const lockPath = path.join(rootDir, 'package-lock.json');
  if (fs.existsSync(lockPath)) {
    let lock;
    try {
      lock = JSON.parse(fs.readFileSync(lockPath, 'utf8'));
    } catch (error) {
      errors.push(`package-lock.json is not valid JSON: ${error.message}`);
      return null;
    }
    if (lock.version !== parsed.semver || lock.packages?.['']?.version !== parsed.semver) {
      errors.push(
        `package-lock.json must match package.json version ${parsed.semver}; run \`npm run version:set -- v${parsed.display}\`.`
      );
    }
  }
  return parsed;
}

export function classifyBranch(branchName) {
  const branch = String(branchName ?? '').trim();
  if (!branch) return { valid: false, kind: 'empty', reason: 'Branch name is empty.' };
  if (branch === 'HEAD') return { valid: true, kind: 'detached', branch };
  if (TRUNK_BRANCHES.has(branch)) return { valid: true, kind: 'trunk', branch };

  let match = branch.match(VERSION_LINE_RE);
  if (match) {
    const major = Number(match[1]);
    const minor = Number(match[2]);
    const line = formatLineVersion(major, minor);
    if (branch === line) return { valid: true, kind: 'version-line', branch, major, minor, line };
  }

  match = branch.match(WORK_BRANCH_RE);
  if (match) {
    const [, type, majorText, minorText, slot, slug] = match;
    const major = Number(majorText);
    const minor = Number(minorText);
    const line = formatLineVersion(major, minor);
    if (minorText === String(minor).padStart(2, '0')) {
      return { valid: true, kind: 'work', branch, type, major, minor, slot, line, slug };
    }
  }

  if (ARENA_BRANCH_RE.test(branch)) return { valid: true, kind: 'arena-session', branch };

  return {
    valid: false,
    kind: 'invalid',
    branch,
    reason: [
      `Branch "${branch}" does not match the branch scheme.`,
      'Use a version-line branch as the PR base (for example, v0.01),',
      'an Arena workspace branch (arena/<session-id>-<slug>), or a typed work branch:',
      `  <type>/v<M>.<MM>.xxx-<short-name>   (types: ${WORK_TYPES.join(', ')})`
    ].join('\n')
  };
}

export function validatePrTitle(title, branchInfo = null, repoVersion = null) {
  const trimmed = String(title ?? '').trim();
  const match = trimmed.match(PR_TITLE_RE);
  if (!match) {
    const display = repoVersion?.display ?? '0.01.001';
    return {
      valid: false,
      reason: [
        `PR title "${trimmed}" must follow the versioned title scheme.`,
        `Use: [v${display}] <type>: <short summary>`,
        `Allowed types: ${PR_TYPES.join(', ')}`
      ].join('\n')
    };
  }

  const [, majorText, minorText, patchText, type, summary] = match;
  const major = Number(majorText);
  const minor = Number(minorText);
  const patch = Number(patchText);
  if (minorText !== String(minor).padStart(2, '0')) {
    return { valid: false, reason: 'The PR title must use the canonical, zero-padded version-line format.' };
  }
  if (patch < 1 || patch > 999 || !summary.trim()) {
    return { valid: false, reason: 'PR slot must be 001–999 and the summary must not be empty.' };
  }

  const display = formatDisplayVersion(major, minor, patch);
  const line = formatLineVersion(major, minor);
  if (repoVersion && display !== repoVersion.display) {
    return {
      valid: false,
      reason: `PR title version v${display} does not match package.json version ${repoVersion.semver} (v${repoVersion.display}).`
    };
  }
  if (branchInfo?.kind === 'work') {
    if (branchInfo.type !== type) {
      return { valid: false, reason: `PR type "${type}" does not match working-branch type "${branchInfo.type}".` };
    }
    if (branchInfo.line !== line) {
      return { valid: false, reason: `PR line ${line} does not match working-branch line ${branchInfo.line}.` };
    }
    if (branchInfo.slot !== 'xxx' && Number(branchInfo.slot) !== patch) {
      return { valid: false, reason: `PR slot .${patchText} does not match branch slot .${branchInfo.slot}.` };
    }
  }
  return { valid: true, major, minor, patch, type, summary, display, line };
}

export function validatePrBase(baseBranch, prVersion, { allowMain = false } = {}) {
  const base = classifyBranch(baseBranch);
  if (allowMain && base.kind === 'trunk' && base.branch === 'main') {
    return { valid: true, line: prVersion?.line ?? null, bootstrap: true };
  }
  if (!base.valid || base.kind !== 'version-line') {
    return { valid: false, reason: `PR base "${baseBranch}" must be a version-line branch such as v0.01.` };
  }
  if (prVersion && base.line !== prVersion.line) {
    return { valid: false, reason: `PR base ${base.line} does not match PR title line ${prVersion.line}.` };
  }
  return { valid: true, line: base.line, bootstrap: false };
}

export function validateTag(tagName, repoVersion = null) {
  const match = String(tagName ?? '').trim().match(TAG_RE);
  if (!match) return { valid: false, reason: `Tag "${tagName}" must use v<M>.<MM>.<PPP>, for example v0.01.001.` };
  const major = Number(match[1]);
  const minor = Number(match[2]);
  const patch = Number(match[3]);
  if (match[2] !== String(minor).padStart(2, '0')) {
    return { valid: false, reason: 'Tag must use the canonical, zero-padded version-line format.' };
  }
  if (patch < 1 || patch > 999) return { valid: false, reason: 'Tag PR slot must be between 001 and 999.' };
  const display = formatDisplayVersion(major, minor, patch);
  const semver = `${major}.${minor}.${patch}`;
  if (repoVersion && semver !== repoVersion.semver) {
    return { valid: false, reason: `Tag v${display} does not match package.json version ${repoVersion.semver}.` };
  }
  return { valid: true, display, semver };
}

export function nextVersion(currentVersion) {
  const current = typeof currentVersion === 'string' ? parseAnyVersion(currentVersion) : currentVersion;
  if (!current || current.patch < 1 || current.patch > 999) {
    throw new Error('Current version must have a PR slot from 001 to 999.');
  }
  if (current.patch < 999) {
    return `${current.major}.${current.minor}.${current.patch + 1}`;
  }
  // After .999, start the next version line at .001 (v0.01.999 -> v0.02.001).
  return `${current.major}.${current.minor + 1}.1`;
}

export function writeRepoVersion(targetVersion, rootDir = ROOT) {
  const parsed = parseAnyVersion(targetVersion);
  if (!parsed || parsed.patch < 1 || parsed.patch > 999) {
    throw new Error(`Invalid version "${targetVersion}". Use v<M>.<MM>.001 through v<M>.<MM>.999 (or matching SemVer).`);
  }
  const packagePath = path.join(rootDir, 'package.json');
  if (!fs.existsSync(packagePath)) throw new Error('package.json is missing.');
  const pkg = JSON.parse(fs.readFileSync(packagePath, 'utf8'));
  pkg.version = parsed.semver;
  fs.writeFileSync(packagePath, `${JSON.stringify(pkg, null, 2)}\n`);

  const lockPath = path.join(rootDir, 'package-lock.json');
  if (fs.existsSync(lockPath)) {
    const lock = JSON.parse(fs.readFileSync(lockPath, 'utf8'));
    lock.version = parsed.semver;
    if (lock.packages?.['']) lock.packages[''].version = parsed.semver;
    fs.writeFileSync(lockPath, `${JSON.stringify(lock, null, 2)}\n`);
  }
  return parsed;
}

function detectCurrentBranch() {
  try {
    return execFileSync('git', ['rev-parse', '--abbrev-ref', 'HEAD'], {
      cwd: ROOT,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore']
    }).trim();
  } catch {
    return '';
  }
}

function slugify(text) {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').replace(/-{2,}/g, '-');
}

function runSuggest(args) {
  const { parsed: current } = readRepoVersionInfo();
  if (!current) throw new Error('Could not read a valid version from package.json.');
  let target = current;
  const words = [];
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === '--version' && args[i + 1]) {
      target = parseAnyVersion(args[i + 1]);
      if (!target || target.patch < 1 || target.patch > 999) throw new Error('Invalid --version; use v0.01.001 through v0.01.999.');
      i += 1;
    } else {
      words.push(args[i]);
    }
  }
  const [type, ...descriptionWords] = words;
  const description = descriptionWords.join(' ').trim();
  if (!PR_TYPES.includes(type) || !description) {
    throw new Error(`Usage: npm run branch:suggest -- <type> <short description> [--version v0.01.002]\nTypes: ${PR_TYPES.join(', ')}`);
  }
  const slug = slugify(description);
  if (!slug) throw new Error('The description must contain at least one letter or number.');
  const title = `[v${target.display}] ${type}: ${description.replace(/\s+/g, ' ')}`;
  console.log(`PR target line : ${target.line}`);
  console.log(`PR title       : ${title}`);
  console.log(`Optional branch: ${type}/${target.line}.xxx-${slug}`);
  console.log('Arena note     : keep working commits on the assigned workspace branch; do not rename it.');
}

function parseArgs(argv) {
  const options = { suggest: false, suggestArgs: [], setVersion: null, nextVersion: false, branch: null, prTitle: null, base: null, tag: null, allowMainBase: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--suggest') {
      options.suggest = true;
      options.suggestArgs = argv.slice(i + 1);
      break;
    }
    if (arg === '--set-version' && argv[i + 1] !== undefined) options.setVersion = argv[++i];
    else if (arg === '--next-version') options.nextVersion = true;
    else if (arg === '--branch' && argv[i + 1] !== undefined) options.branch = argv[++i];
    else if (arg === '--pr-title' && argv[i + 1] !== undefined) options.prTitle = argv[++i];
    else if (arg === '--base' && argv[i + 1] !== undefined) options.base = argv[++i];
    else if (arg === '--tag' && argv[i + 1] !== undefined) options.tag = argv[++i];
    else if (arg === '--allow-main-base') options.allowMainBase = true;
  }
  return options;
}

function loadGitHubContext(options) {
  const eventName = process.env.GITHUB_EVENT_NAME;
  const eventPath = process.env.GITHUB_EVENT_PATH;
  if ((eventName === 'pull_request' || eventName === 'pull_request_target') && eventPath && fs.existsSync(eventPath)) {
    const payload = JSON.parse(fs.readFileSync(eventPath, 'utf8'));
    options.branch ??= payload.pull_request?.head?.ref ?? null;
    options.base ??= payload.pull_request?.base?.ref ?? null;
    options.prTitle ??= payload.pull_request?.title ?? null;
  } else if (process.env.GITHUB_REF_TYPE === 'tag' && process.env.GITHUB_REF_NAME) {
    options.tag ??= process.env.GITHUB_REF_NAME;
  } else if (process.env.GITHUB_REF_TYPE === 'branch' && process.env.GITHUB_REF_NAME) {
    options.branch ??= process.env.GITHUB_REF_NAME;
  }
}

function main() {
  const options = parseArgs(process.argv.slice(2));
  if (options.suggest) {
    runSuggest(options.suggestArgs);
    return;
  }

  if (options.setVersion !== null || options.nextVersion) {
    const { parsed: current } = readRepoVersionInfo();
    if (!current) throw new Error('Could not read a valid version from package.json.');
    const target = options.nextVersion ? nextVersion(current) : options.setVersion;
    const updated = writeRepoVersion(target);
    console.log(`Updated version to v${updated.display} (SemVer ${updated.semver}, PR base ${updated.line}).`);
    return;
  }

  loadGitHubContext(options);
  const errors = [];
  const notes = [];
  const repoVersion = validateVersionSync(errors);
  if (repoVersion && errors.length === 0) {
    notes.push(`Version sync OK: v${repoVersion.display} (SemVer ${repoVersion.semver}).`);
  }

  let branchInfo = null;
  if (!options.tag) {
    const branchName = options.branch ?? detectCurrentBranch();
    if (branchName) {
      branchInfo = classifyBranch(branchName);
      if (!branchInfo.valid) errors.push(branchInfo.reason);
      else notes.push(`Branch OK: ${branchInfo.branch} (${branchInfo.kind}).`);
    }
  }

  let prInfo = null;
  if (options.prTitle !== null) {
    prInfo = validatePrTitle(options.prTitle, branchInfo, repoVersion);
    if (!prInfo.valid) errors.push(prInfo.reason);
    else notes.push(`PR title OK: [v${prInfo.display}] ${prInfo.type}: ${prInfo.summary}`);
    if (options.base !== null && prInfo.valid) {
      const baseInfo = validatePrBase(options.base, prInfo, { allowMain: options.allowMainBase });
      if (!baseInfo.valid) errors.push(baseInfo.reason);
      else notes.push(baseInfo.bootstrap
        ? `PR base OK: main (explicit repository override; version line ${baseInfo.line}).`
        : `PR base OK: ${baseInfo.line}.`);
    }
  }

  if (options.tag !== null) {
    const tagInfo = validateTag(options.tag, repoVersion);
    if (!tagInfo.valid) errors.push(tagInfo.reason);
    else notes.push(`Tag OK: v${tagInfo.display} (SemVer ${tagInfo.semver}).`);
  }

  for (const note of notes) console.log(`✓ ${note}`);
  if (errors.length) {
    console.error('\n✗ Version / naming check failed:\n');
    for (const error of errors) console.error(`${error}\n`);
    process.exitCode = 1;
  }
}

const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  try {
    main();
  } catch (error) {
    console.error(`Version / naming check failed: ${error.message}`);
    process.exitCode = 1;
  }
}
