import Link from "next/link";
import { FileQuestion } from "lucide-react";

import { EmptyState } from "@/components/common";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <EmptyState
      icon={FileQuestion}
      title="Page not found"
      description="This page does not exist in DocuMind."
      action={
        <Button asChild size="sm">
          <Link href="/">Back to overview</Link>
        </Button>
      }
    />
  );
}
