import archiver from "archiver";
import cors from "cors";
import express from "express";
import fs from "fs";
import fsp from "fs/promises";
import multer from "multer";
import path from "path";
import { fileURLToPath } from "url";
import { execFile } from "child_process";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, "..", "..");

const PYTHON_BIN = process.env.PYTHON_BIN || "c:/python314/python.exe";
const PORT = Number(process.env.PORT || 8787);
const JOBS_DIR = path.join(__dirname, "jobs");

const app = express();
app.use(cors());
app.use(express.json());

const upload = multer({
  storage: multer.memoryStorage(),
  limits: { fileSize: 10 * 1024 * 1024 },
});

function runPython(scriptName, args = []) {
  const scriptPath = path.join(repoRoot, scriptName);
  return new Promise((resolve, reject) => {
    execFile(PYTHON_BIN, [scriptPath, ...args], { cwd: repoRoot }, (error, stdout, stderr) => {
      if (error) {
        reject(
          new Error(
            [
              `Failed: ${scriptName}`,
              `Args: ${args.join(" ")}`,
              stdout ? `STDOUT:\n${stdout}` : "",
              stderr ? `STDERR:\n${stderr}` : "",
            ]
              .filter(Boolean)
              .join("\n")
          )
        );
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}

function makeJobId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

async function ensureJobDirs(jobId) {
  const jobDir = path.join(JOBS_DIR, jobId);
  const testcaseDir = path.join(jobDir, "TestCases");
  const resultsDir = path.join(jobDir, "results");
  await fsp.mkdir(testcaseDir, { recursive: true });
  await fsp.mkdir(resultsDir, { recursive: true });
  return { jobDir, testcaseDir, resultsDir };
}

async function createZip(jobId, resultsDir) {
  const zipPath = path.join(resultsDir, "final_results.zip");
  await new Promise((resolve, reject) => {
    const output = fs.createWriteStream(zipPath);
    const archive = archiver("zip", { zlib: { level: 9 } });

    output.on("close", resolve);
    archive.on("error", reject);

    archive.pipe(output);
    archive.directory(resultsDir, false);
    archive.finalize();
  });
  return zipPath;
}

app.get("/api/health", (_req, res) => {
  res.json({ ok: true, service: "Vehicle Routing Optimization API" });
});

app.post("/api/solve", upload.single("testcase"), async (req, res) => {
  if (!req.file) {
    res.status(400).json({ error: "Missing testcase file." });
    return;
  }

  if (!req.file.originalname.toLowerCase().endsWith(".xlsx")) {
    res.status(400).json({ error: "Only .xlsx testcase files are supported." });
    return;
  }

  const jobId = makeJobId();

  try {
    const { testcaseDir, resultsDir } = await ensureJobDirs(jobId);
    const testcasePath = path.join(testcaseDir, "TestCase_USER.xlsx");
    await fsp.writeFile(testcasePath, req.file.buffer);

    await runPython("solve_ortools.py", ["--input", testcasePath, "--output", path.join(resultsDir, "results_ortools.json"), "--time-limit", "45"]);
    await runPython("solve_alns.py", ["--input", testcasePath, "--output", path.join(resultsDir, "results_alns.json"), "--runtime", "20"]);
    await runPython("solve_greedy.py", ["--input", testcasePath, "--output", path.join(resultsDir, "results_greedy.json")]);
    await runPython("compare_solvers.py", [
      "--results-dir",
      resultsDir,
      "--testcases-dir",
      testcaseDir,
      "--output",
      path.join(resultsDir, "comparison_summary.json"),
    ]);

    const summaryPath = path.join(resultsDir, "comparison_summary.json");
    const summaryRaw = await fsp.readFile(summaryPath, "utf-8");
    const summary = JSON.parse(summaryRaw);

    await createZip(jobId, resultsDir);

    res.json({
      jobId,
      summary,
      files: {
        comparison: `/api/jobs/${jobId}/download/comparison_summary.json`,
        ortools: `/api/jobs/${jobId}/download/results_ortools.json`,
        alns: `/api/jobs/${jobId}/download/results_alns.json`,
        greedy: `/api/jobs/${jobId}/download/results_greedy.json`,
        zip: `/api/jobs/${jobId}/download/final_results.zip`,
      },
    });
  } catch (error) {
    res.status(500).json({ error: error.message || "Solving failed." });
  }
});

app.get("/api/jobs/:jobId/download/:fileName", async (req, res) => {
  const { jobId, fileName } = req.params;
  const resultsDir = path.join(JOBS_DIR, jobId, "results");
  const targetPath = path.join(resultsDir, path.basename(fileName));

  try {
    await fsp.access(targetPath);
    res.download(targetPath);
  } catch {
    res.status(404).json({ error: "File not found." });
  }
});

app.listen(PORT, async () => {
  await fsp.mkdir(JOBS_DIR, { recursive: true });
  console.log(`Vehicle Routing Optimization API listening on http://localhost:${PORT}`);
});
