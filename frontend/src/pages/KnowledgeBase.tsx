import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, FileText, RefreshCw, Search, Trash2, UploadCloud } from "lucide-react";
import { toast } from "sonner";
import { documentsService } from "@/services/rag.service";
import { extractApiError } from "@/services/api";
import { useAuth } from "@/context/AuthContext";
import { AuthBanner, ErrorBanner, PageHeader } from "@/components/common/StatusStates";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Input,
  Skeleton,
} from "@/components/ui/primitives";
import { formatBytes } from "@/utils/cn";

const ACCEPTED = ".pdf,.docx,.txt,.md,.csv,.html";

export default function KnowledgeBase() {
  const { isAuthenticated } = useAuth();
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("ALL");
  const [dragActive, setDragActive] = useState(false);

  const docsQuery = useQuery({
    queryKey: ["documents"],
    queryFn: documentsService.list,
    enabled: isAuthenticated,
    retry: 0,
  });

  const uploadMutation = useMutation({
    mutationFn: async (files: File[]) => {
      const results = [];
      for (const file of files) {
        results.push(await documentsService.upload(file));
      }
      return results;
    },
    onSuccess: (results) => {
      const added = results.reduce((acc, r) => acc + r.chunks_added, 0);
      toast.success(`Uploaded ${results.length} file(s) — ${added} new chunks indexed`);
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["system-ready"] });
    },
    onError: (err) => toast.error(extractApiError(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (name: string) => documentsService.remove(name),
    onSuccess: (_data, name) => {
      toast.success(`Deleted ${name}`);
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["system-ready"] });
    },
    onError: (err) => toast.error(extractApiError(err)),
  });

  const documents = useMemo(() => docsQuery.data?.documents ?? [], [docsQuery.data]);
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return documents.filter((d) => {
      const matchSearch = !q || d.name.toLowerCase().includes(q);
      const matchType = typeFilter === "ALL" || d.file_type.toUpperCase() === typeFilter;
      return matchSearch && matchType;
    });
  }, [documents, search, typeFilter]);

  const fileTypes = Array.from(new Set(documents.map((d) => d.file_type.toUpperCase())));

  const onFiles = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    uploadMutation.mutate(Array.from(fileList));
  };

  return (
    <div>
      <PageHeader
        title="Knowledge Base"
        description="Upload, inspect, deduplicate, and manage documents indexed in ChromaDB."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => docsQuery.refetch()}
            disabled={!isAuthenticated}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        }
      />

      <AuthBanner />
      {docsQuery.isError && <ErrorBanner message={extractApiError(docsQuery.error)} />}

      <Card className="mb-6">
        <CardContent className="p-5">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              onFiles(e.dataTransfer.files);
            }}
            className={`flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-8 text-center transition-colors ${
              dragActive
                ? "border-primary bg-primary/10"
                : "border-border bg-secondary/25 hover:border-primary/40"
            }`}
          >
            <UploadCloud className="mb-2 h-8 w-8 text-primary" />
            <div className="text-sm font-medium">Drag & drop documents to ingest</div>
            <p className="mt-1 text-xs text-muted-foreground">
              Supports PDF, DOCX, TXT, Markdown, CSV, and HTML with SHA-256 deduplication
            </p>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPTED}
              className="hidden"
              onChange={(e) => onFiles(e.target.files)}
            />
            <Button
              size="sm"
              className="mt-4"
              disabled={!isAuthenticated || uploadMutation.isPending}
              onClick={() => fileInputRef.current?.click()}
            >
              {uploadMutation.isPending ? "Uploading & Indexing..." : "Select Files"}
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <CardTitle>Indexed Documents</CardTitle>
            <CardDescription>{documents.length} document(s) currently tracked</CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                placeholder="Search documents..."
                className="h-8 w-48 pl-8 text-xs"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <select
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              className="h-8 rounded-md border border-input bg-background px-2 text-xs"
            >
              <option value="ALL">All Types</option>
              {fileTypes.map((ft) => (
                <option key={ft} value={ft}>
                  {ft}
                </option>
              ))}
            </select>
          </div>
        </CardHeader>
        <CardContent>
          {docsQuery.isLoading ? (
            <div className="space-y-2">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : filtered.length === 0 ? (
            <EmptyState
              icon={Database}
              title="No documents found"
              description={
                isAuthenticated
                  ? "Upload a document above or adjust your search filter."
                  : "Connect your API key to inspect indexed ChromaDB documents."
              }
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-border text-muted-foreground">
                  <tr>
                    <th className="pb-2.5 font-medium">Document Name</th>
                    <th className="pb-2.5 font-medium">Type</th>
                    <th className="pb-2.5 font-medium">Size</th>
                    <th className="pb-2.5 font-medium">Chunks</th>
                    <th className="pb-2.5 font-medium">Status</th>
                    <th className="pb-2.5 font-medium">Last Updated</th>
                    <th className="pb-2.5 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60">
                  {filtered.map((doc) => (
                    <tr key={doc.name} className="hover:bg-accent/40">
                      <td className="py-2.5">
                        <div className="flex items-center gap-2 font-medium">
                          <FileText className="h-3.5 w-3.5 text-indigo-400" />
                          <span>{doc.name}</span>
                        </div>
                        {doc.sections?.length > 0 && (
                          <div className="mt-0.5 text-[10px] text-muted-foreground">
                            Sections: {doc.sections.slice(0, 3).join(", ")}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5">
                        <Badge tone="neutral">{doc.file_type}</Badge>
                      </td>
                      <td className="py-2.5 text-muted-foreground">{formatBytes(doc.size_bytes)}</td>
                      <td className="py-2.5 tabular-nums">{doc.chunks}</td>
                      <td className="py-2.5">
                        <Badge tone={doc.status === "INDEXED" ? "success" : "warning"}>
                          {doc.status}
                        </Badge>
                      </td>
                      <td className="py-2.5 text-muted-foreground">
                        {doc.last_updated ? new Date(doc.last_updated).toLocaleDateString() : "—"}
                      </td>
                      <td className="py-2.5 text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 text-rose-400 hover:bg-rose-500/10 hover:text-rose-300"
                          onClick={() => {
                            if (window.confirm(`Delete "${doc.name}" and its chunks from ChromaDB?`)) {
                              deleteMutation.mutate(doc.name);
                            }
                          }}
                          disabled={deleteMutation.isPending}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          Delete
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
