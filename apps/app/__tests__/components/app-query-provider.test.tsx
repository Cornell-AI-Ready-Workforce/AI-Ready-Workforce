import { render, screen } from "@testing-library/react"
import { useQuery } from "@tanstack/react-query"

import { AppQueryProvider } from "@/components/app-query-provider"

function QueryConsumer() {
  const query = useQuery({
    queryKey: ["provider-smoke"],
    queryFn: async () => "query ready",
  })

  return <p>{query.data ?? "loading"}</p>
}

describe("AppQueryProvider", () => {
  it("provides a query client to interactive descendants", async () => {
    render(
      <AppQueryProvider>
        <QueryConsumer />
      </AppQueryProvider>,
    )

    expect(await screen.findByText("query ready")).toBeInTheDocument()
  })
})
