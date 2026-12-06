export function DiffView({ diff }: { diff: string }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-code py-2 font-mono text-xs leading-5 text-[#d3def0]">
      {diff.split("\n").map((line, i) => {
        const style =
          line.startsWith("+++") || line.startsWith("---")
            ? "text-muted font-semibold"
            : line.startsWith("+")
              ? "bg-emerald-500/15 text-emerald-200"
              : line.startsWith("-")
                ? "bg-rose-500/15 text-rose-200"
                : line.startsWith("@@")
                  ? "text-sky-300"
                  : "";
        return (
          <div key={i} className={`whitespace-pre px-3 ${style}`}>
            {line || " "}
          </div>
        );
      })}
    </div>
  );
}
