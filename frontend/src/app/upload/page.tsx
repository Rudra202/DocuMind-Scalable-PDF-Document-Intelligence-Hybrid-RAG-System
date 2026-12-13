import type { Metadata } from "next";

import { UploadManager } from "@/components/upload/upload-manager";

export const metadata: Metadata = { title: "Upload Documents" };

export default function UploadPage() {
  return <UploadManager />;
}
