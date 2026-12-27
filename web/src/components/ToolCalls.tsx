import type { ToolTrace } from '../types';

export function ToolCalls({ trace }: { trace?: ToolTrace[] }) {
  if (!trace?.length) return null;
  return (
    <details className="tool-trace">
      <summary>Tool calls ({trace.length})</summary>
      <ol aria-label="Tool call trace">
        {trace.map((step, index) => (
          <li key={index}>
            <span>{step.tool.replaceAll('_', ' ')}</span>
            <span>
              {step.status}
              {step.ms === undefined ? '' : ` · ${Math.round(step.ms)} ms`}
            </span>
          </li>
        ))}
      </ol>
    </details>
  );
}
