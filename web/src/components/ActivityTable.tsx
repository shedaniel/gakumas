import { Inbox } from "lucide-react";
import { Empty } from "@/components/common";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { LogRow } from "@/lib/gateway";

function fmtTime(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
}

export function ActivityTable({ rows, limit }: { rows: LogRow[]; limit?: number }) {
  const shown = limit ? rows.slice(0, limit) : rows;
  return (
    <Table className="text-[13px]">
      <TableHeader className="sticky top-0 z-10 bg-background">
        <TableRow className="hover:bg-transparent">
          <TableHead className="h-8 px-3 text-xs font-medium text-muted-foreground">Time</TableHead>
          <TableHead className="h-8 px-3 text-xs font-medium text-muted-foreground">Topic</TableHead>
          <TableHead className="h-8 w-full px-3 text-xs font-medium text-muted-foreground">Detail</TableHead>
          <TableHead className="h-8 px-3 text-xs font-medium text-muted-foreground max-sm:hidden">Source</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {shown.length === 0 && (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={4} className="p-0">
              <Empty icon={Inbox}>No activity</Empty>
            </TableCell>
          </TableRow>
        )}
        {shown.map((r) => (
          <TableRow key={r.id} className="border-0 even:bg-stripe hover:bg-accent">
            <TableCell className="px-3 py-1.5 text-muted-foreground tabular-nums">{fmtTime(r.ts)}</TableCell>
            <TableCell className="px-3 py-1.5 font-medium">{r.topic}</TableCell>
            <TableCell className="px-3 py-1.5 font-mono text-xs">{r.detail}</TableCell>
            <TableCell className="px-3 py-1.5 text-muted-foreground max-sm:hidden">{r.source || "—"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
