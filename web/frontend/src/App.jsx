import { useMemo, useState } from "react";

export default function App() {
  const [file, setFile] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  const selectedCases = useMemo(() => {
    if (!result?.summary?.cases) return [];
    return result.summary.cases.map((entry) => {
      const metrics =
        entry.best_metrics ||
        entry.solver_metrics?.[entry.best_solver] || {
          assigned_pickups: 0,
          on_time_dropoffs: 0,
          optimized_cost: 0,
          optimized_employee_time_min: 0,
        };

      return {
        testCase: entry.test_case,
        totalEmployees: entry.total_employees ?? metrics.assigned_pickups,
        assigned: metrics.assigned_pickups,
        onTime: metrics.on_time_dropoffs,
        cost: metrics.optimized_cost,
      };
    });
  }, [result]);

  const totals = useMemo(() => {
    return selectedCases.reduce(
      (acc, row) => {
        acc.employees += Number(row.totalEmployees || 0);
        acc.assigned += Number(row.assigned || 0);
        acc.onTime += Number(row.onTime || 0);
        acc.cost += Number(row.cost || 0);
        return acc;
      },
      { employees: 0, assigned: 0, onTime: 0, cost: 0 }
    );
  }, [selectedCases]);

  const perCaseRows = useMemo(() => {
    return selectedCases;
  }, [selectedCases]);

  async function handleSolve(event) {
    event.preventDefault();
    setError("");
    setResult(null);

    if (!file) {
      setError("Please upload one testcase .xlsx file first.");
      return;
    }

    const formData = new FormData();
    formData.append("testcase", file);

    try {
      setLoading(true);
      const response = await fetch("/api/solve", {
        method: "POST",
        body: formData,
      });
      const payload = await response.json();
      if (!response.ok) {
        throw new Error(payload?.error || "Failed to solve testcase.");
      }
      setResult(payload);
    } catch (solveError) {
      setError(solveError.message || "Unexpected error while solving.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="app-shell">
      <header className="hero">
        <div className="hero-glow" />
        <p className="hero-kicker">Smart Fleet Intelligence</p>
        <h1>Vehicle Routing Optimization</h1>
        <p className="hero-subtitle">
          Upload a testcase and get optimized routing results with clear assignment, on-time, and cost metrics.
        </p>
      </header>

      <main className="content-grid">
        <section className="card upload-card">
          <h2>Upload Testcase</h2>
          <p>Supported format: .xlsx</p>

          <form onSubmit={handleSolve} className="upload-form">
            <label className="file-box" htmlFor="testcase-file">
              <input
                id="testcase-file"
                type="file"
                accept=".xlsx"
                onChange={(event) => setFile(event.target.files?.[0] || null)}
              />
              <span>{file ? file.name : "Choose testcase file"}</span>
            </label>

            <button type="submit" disabled={loading} className="primary-btn">
              {loading ? "Solving..." : "Solve & Compare"}
            </button>
          </form>

          {error ? <div className="error-box">{error}</div> : null}
        </section>

        <section className="card results-card">
          <h2>Final Result</h2>

          {!result ? (
            <p className="placeholder">Run a testcase to view solver comparison and downloads.</p>
          ) : (
            <>
              <div className="metrics-grid">
                <div className="metric-card">
                  <p>Total Employees</p>
                  <strong>{totals.employees}</strong>
                </div>
                <div className="metric-card">
                  <p>Assigned Pickups</p>
                  <strong>{totals.assigned}</strong>
                </div>
                <div className="metric-card">
                  <p>On-Time Dropoffs</p>
                  <strong>{totals.onTime}</strong>
                </div>
                <div className="metric-card">
                  <p>Total Optimized Cost</p>
                  <strong>{totals.cost.toFixed(2)}</strong>
                </div>
              </div>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Testcase</th>
                      <th>Employees</th>
                      <th>Assigned</th>
                      <th>On-Time</th>
                      <th>Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {perCaseRows.map((row) => (
                      <tr key={row.testCase}>
                        <td>{row.testCase}</td>
                        <td>{row.totalEmployees}</td>
                        <td>{row.assigned}</td>
                        <td>{row.onTime}</td>
                        <td>{Number(row.cost).toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="download-grid">
                <a href={result.files?.zip} className="download-btn featured">
                  Download Complete Report (.zip)
                </a>
              </div>
            </>
          )}
        </section>
      </main>
    </div>
  );
}
