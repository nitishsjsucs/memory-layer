// The Team screen: learning from each other's workflows. You and your spaces, the scan, then four tabs: the library of
// what teammates shared, a comparison with suggestions, what you shared, and the members you pinned.
import { BookOpen, FolderKanban, GitCompareArrows, Share2, Users } from "lucide-react"
import { api } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { href, navigate, useAsync, useRoute } from "@/lib/hooks"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { PageHeader } from "@/components/bits"
import { ErrorBlock, LoadingBlock, StaleNote } from "@/components/states"
import { ComparePanel } from "./compare"
import { LibraryPanel } from "./library"
import { MembersPanel } from "./members"
import { ScanPanel } from "./scan"
import { SharedPanel } from "./shared"
import { YouPanel } from "./you"

type Tab = "library" | "compare" | "shared" | "members"

const TABS = [
  { id: "library", label: "Library", icon: BookOpen },
  { id: "compare", label: "Compare", icon: GitCompareArrows },
  { id: "shared", label: "What you shared", icon: Share2 },
  { id: "members", label: "Members", icon: Users },
] as const

export function TeamView() {
  const { online } = useConnection()
  const { query } = useRoute()
  const q = query.get("tab")
  const tab: Tab = q === "compare" || q === "shared" || q === "members" ? q : "library"
  const overview = useAsync(() => api.team(), [], { enabled: online, refreshOn: ["team", "routine"] })
  const o = overview.data
  const ready = !!o?.identity && o.spaces.length > 0

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1180px] space-y-4">
        <PageHeader
          title="Team"
          description="Learn from how your teammates do the same jobs. Only what each person previewed and pressed Share on leaves their Mac, sealed for the teammates they pinned. Comparisons and suggestions are shown only to you."
          actions={
            <>
              <StaleNote state={overview} />
              <a
                href={href("/projects")}
                className="inline-flex items-center gap-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
              >
                <FolderKanban className="size-3.5" aria-hidden /> Project notes and drafts
              </a>
            </>
          }
        />
        {!o ? (
          <div className="rounded-xl border bg-card">
            {overview.error ? (
              <ErrorBlock title="Couldn't load your team" error={overview.error} onRetry={overview.reload} />
            ) : (
              <LoadingBlock label="Loading your team…" />
            )}
          </div>
        ) : (
          <>
            <YouPanel o={o} onChanged={overview.reload} />
            {ready && (
              <>
                <ScanPanel o={o} onScanned={overview.reload} />
                <Tabs value={tab} onValueChange={(v) => navigate("/team", { ...Object.fromEntries(query), tab: v === "library" ? null : v })} className="gap-3">
                  <TabsList aria-label="Team views">
                    {TABS.map(({ id, label, icon: Icon }) => (
                      <TabsTrigger key={id} value={id} className="px-2.5 text-[12.5px]">
                        <Icon className="size-3.5" aria-hidden /> {label}
                      </TabsTrigger>
                    ))}
                  </TabsList>
                  <TabsContent value="library">
                    <LibraryPanel />
                  </TabsContent>
                  <TabsContent value="compare">
                    <ComparePanel o={o} workflowId={query.get("workflow")} itemId={query.get("item")} />
                  </TabsContent>
                  <TabsContent value="shared">
                    <SharedPanel o={o} />
                  </TabsContent>
                  <TabsContent value="members">
                    <MembersPanel spaces={o.spaces} />
                  </TabsContent>
                </Tabs>
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}
