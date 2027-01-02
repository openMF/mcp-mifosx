// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

func TestLargeNumericIDsAvoidScientificNotation(t *testing.T) {
	var mu sync.Mutex
	var recorded []string
	var putBody map[string]any

	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		recorded = append(recorded, r.Method+" "+r.URL.RequestURI())
		if r.Method == http.MethodPut && strings.Contains(r.URL.Path, "/identifiers/") {
			_ = json.NewDecoder(r.Body).Decode(&putBody)
		}
		mu.Unlock()

		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		if r.Method == http.MethodGet && strings.Contains(r.URL.Path, "/identifiers/") {
			_, _ = w.Write([]byte(`{"documentType":{"id":1},"documentKey":"old","description":"id"}`))
			return
		}
		_, _ = w.Write([]byte(`{"id":1000000,"resourceId":1000000}`))
	}))
	defer bank.Close()

	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(err)
	}
	defer local.Close()

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "large-id-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}

	// 1. Path var: get_client with float64 1000000
	res, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "get_client", Arguments: map[string]any{"clientId": float64(1000000)},
	}})
	if err != nil || res.IsError {
		t.Fatalf("get_client failed: %v %+v", err, res)
	}
	if txt := res.Content[0].(mcp.TextContent).Text; !strings.Contains(txt, "Client ID: 1000000.") || strings.Contains(txt, "1e+06") {
		t.Fatalf("unexpected get_client output: %s", txt)
	}

	// 2. Query var: get_overdue_loans with float64 1000000
	if _, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "get_overdue_loans", Arguments: map[string]any{"clientId": float64(1000000)},
	}}); err != nil {
		t.Fatal(err)
	}

	// 3. Bulk tool: bulk_apply_charges_to_batch
	if _, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "bulk_apply_charges_to_batch",
		Arguments: map[string]any{
			"clientIds": []any{float64(1000000)},
			"chargeId":  float64(5),
		},
	}}); err != nil {
		t.Fatal(err)
	}

	// 4. Identifiers: update_client_identifier with numeric IDs and documentKey 123456789
	if _, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "update_client_identifier",
		Arguments: map[string]any{
			"clientId":     float64(1000000),
			"identifierId": float64(2000000),
			"documentKey":  float64(123456789),
		},
	}}); err != nil {
		t.Fatal(err)
	}

	// 5. Documents: create_client_document
	if _, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "create_client_document",
		Arguments: map[string]any{
			"clientId": float64(1000000),
			"name":     "id.pdf",
		},
	}}); err != nil {
		t.Fatal(err)
	}

	mu.Lock()
	defer mu.Unlock()
	joined := strings.Join(recorded, "\n")
	if strings.Contains(joined, "1e+06") || strings.Contains(joined, "1e%2B06") || strings.Contains(joined, "2e+06") {
		t.Fatalf("scientific notation leaked into requests:\n%s", joined)
	}
	for _, want := range []string{
		"GET /clients/1000000",
		"GET /loans?clientId=1000000",
		"POST /clients/1000000/charges",
		"PUT /clients/1000000/identifiers/2000000",
		"POST /clients/1000000/documents",
	} {
		if !strings.Contains(joined, want) {
			t.Fatalf("missing expected request %q in:\n%s", want, joined)
		}
	}
	if putBody["documentKey"] != "123456789" {
		t.Fatalf("expected documentKey=123456789, got %#v", putBody["documentKey"])
	}
}
