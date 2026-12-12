// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// Fineract only accepts POST on savingsaccounts/{id}/transactions (it creates a
// transaction), so a GET there is answered with 405. The history is read from the
// account with its transactions association instead.
func TestGetSavingsTransactionsReadsTheTransactionsAssociation(t *testing.T) {
	account := `{"id":41,"transactions":[{"id":7,"transactionType":{"value":"Deposit"},"amount":500}]}`
	var calls atomic.Int32
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.Method != http.MethodGet || r.URL.RequestURI() != "/savingsaccounts/41?associations=transactions" {
			t.Errorf("unexpected request: %s %s", r.Method, r.URL.RequestURI())
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(account))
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
	init.Params.ClientInfo = mcp.Implementation{Name: "savings-transactions-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}

	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "get_savings_transactions", Arguments: map[string]any{"savingsId": 41},
	}})
	if err != nil {
		t.Fatal(err)
	}
	if calls.Load() != 1 {
		t.Errorf("sent %d requests, want 1", calls.Load())
	}
	if result.IsError || len(result.Content) != 1 {
		t.Fatalf("unexpected MCP result: %+v", result)
	}
	message, ok := result.Content[0].(mcp.TextContent)
	if !ok || !strings.Contains(message.Text, account) {
		t.Fatalf("unexpected MCP message: %+v", result.Content[0])
	}
}
