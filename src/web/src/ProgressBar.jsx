// A progress bar for a pipeline step. With `progress` ({done, total}) it fills; without, it moves back and forth
// to show that the step is working but cannot say how far along it is.
export default function ProgressBar({ progress }) {
  const known = progress && progress.total > 0;
  const pct = known ? Math.min(100, Math.round((progress.done / progress.total) * 100)) : null;
  return (
    <div
      className="progress"
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct ?? undefined}
    >
      <div className={known ? "progress-fill" : "progress-fill moving"} style={known ? { width: `${pct}%` } : undefined} />
      {known && <span className="progress-pct">{pct}%</span>}
    </div>
  );
}
