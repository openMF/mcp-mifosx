// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// callAgainstStub runs one tool against a stub Fineract and returns the URI and
// body of each request it sent, along with the text of the tool result.
func callAgainstStub(t *testing.T, tool string, args map[string]any) (uris, bodies []string, text string) {
	t.Helper()
	var mu sync.Mutex
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Errorf("could not read Fineract request: %v", err)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		mu.Lock()
		uris = append(uris, r.URL.RequestURI())
		bodies = append(bodies, string(body))
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		if _, err := w.Write([]byte(`{}`)); err != nil {
			t.Errorf("could not write Fineract response: %v", err)
		}
	}))
	defer bank.Close()

	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := local.Close(); err != nil {
			t.Errorf("could not close MCP client: %v", err)
		}
	}()

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "large-id-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}
	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: tool, Arguments: args,
	}})
	if err != nil {
		t.Fatal(err)
	}
	for _, content := range result.Content {
		if part, ok := content.(mcp.TextContent); ok {
			text += part.Text
		}
	}
	if len(uris) == 0 {
		t.Fatalf("no request sent, MCP result = %q", text)
	}
	return uris, bodies, text
}

// JSON numbers reach the tools as float64. An ID of 1,000,000 or more must still
// be written to the Fineract URL in plain digits, not as 1e+06.
func TestLargeIdentifiersAreSentInPlainDigits(t *testing.T) {
	const id = float64(1000000)
	tests := []struct {
		name, tool, want string
		args             map[string]any
	}{
		{
			name: "path parameter", tool: "get_client", want: "/clients/1000000",
			args: map[string]any{"clientId": id},
		},
		{
			name: "query parameter", tool: "get_overdue_loans", want: "/loans?clientId=1000000",
			args: map[string]any{"clientId": id},
		},
		{
			name: "bulk request list", tool: "bulk_get_loan_status", want: "/loans/1000000?loanId=1000000",
			args: map[string]any{"requests": `[{"loanId":1000000}]`},
		},
		{
			name: "bulk client profiles", tool: "bulk_get_client_profiles", want: "/clients/1000000",
			args: map[string]any{"clientIds": []any{id}},
		},
		{
			name: "bulk loan summaries", tool: "bulk_get_loan_summaries", want: "/loans/1000000",
			args: map[string]any{"loanIds": []any{id}},
		},
		{
			name: "bulk client charges", tool: "bulk_apply_charges_to_batch", want: "/clients/1000000/charges",
			args: map[string]any{"clientIds": []any{id}, "chargeId": float64(1)},
		},
		{
			name: "bulk repayments", tool: "bulk_make_repayments_native", want: "/loans/1000000/transactions?command=repayment",
			args: map[string]any{"repayments": []any{map[string]any{"loanId": id, "amount": float64(10)}}},
		},
		{
			name: "create document", tool: "create_client_document", want: "/clients/1000000/documents",
			args: map[string]any{"clientId": id, "name": "id.pdf"},
		},
		{
			name: "update document", tool: "update_loan_document", want: "/loans/1000000/documents/2000000",
			args: map[string]any{"loanId": id, "documentId": float64(2000000)},
		},
		{
			name: "create identifier", tool: "create_client_identifier", want: "/clients/1000000/identifiers",
			args: map[string]any{"clientId": id, "documentTypeId": float64(1), "documentKey": "A1"},
		},
		{
			name: "update identifier", tool: "update_client_identifier", want: "/clients/1000000/identifiers/2000000",
			args: map[string]any{"clientId": id, "identifierId": float64(2000000), "documentKey": "A1"},
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			uris, _, _ := callAgainstStub(t, tc.tool, tc.args)
			if uris[0] != tc.want {
				t.Errorf("requested %s, want %s", uris[0], tc.want)
			}
		})
	}
}

func TestLargeIdentifierIsReportedInPlainDigits(t *testing.T) {
	_, _, text := callAgainstStub(t, "get_client", map[string]any{"clientId": float64(1000000)})
	if want := "Client ID: 1000000."; !strings.Contains(text, want) {
		t.Errorf("result %q does not contain %q", text, want)
	}
}

// A document key made only of digits may arrive as a JSON number.
func TestNumericDocumentKeyIsStoredInPlainDigits(t *testing.T) {
	_, bodies, _ := callAgainstStub(t, "update_client_identifier", map[string]any{
		"clientId": "1", "identifierId": "2", "documentKey": float64(123456789),
	})
	if want := `"documentKey":"123456789"`; !strings.Contains(bodies[len(bodies)-1], want) {
		t.Errorf("sent %s, want it to contain %s", bodies[len(bodies)-1], want)
	}
}
