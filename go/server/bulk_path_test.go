// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// callBulkTool sends one bulk tool call through the MCP server to the fake Fineract bank.
func callBulkTool(t *testing.T, bank *httptest.Server, tool, requests string) *mcp.CallToolResult {
	t.Helper()
	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := local.Close(); err != nil {
			t.Errorf("close MCP client: %v", err)
		}
	})

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "bulk-path-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}
	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: tool, Arguments: map[string]any{"requests": requests},
	}})
	if err != nil {
		t.Fatal(err)
	}
	return result
}

// Each request also names the owner client. Client 8 owns savings account 41
// and loan 32, so a call that goes to account 8 or loan 8 reaches the wrong account.
func TestBulkPathUsesTheAccountIDWhenTheClientIDIsAlsoSent(t *testing.T) {
	tests := []struct {
		tool, requests, method, path string
	}{
		{"bulk_get_savings_balances", `[{"clientId":8,"savingsId":41}]`, http.MethodGet, "/savingsaccounts/41"},
		{"bulk_deposit_savings", `[{"clientId":8,"savingsId":41,"transactionAmount":100}]`, http.MethodPost, "/savingsaccounts/41/transactions"},
		{"bulk_close_accounts", `[{"clientId":8,"savingsId":41}]`, http.MethodPost, "/savingsaccounts/41"},
		{"bulk_approve_and_activate_savings", `[{"clientId":8,"savingsId":41}]`, http.MethodPost, "/savingsaccounts/41"},
		{"bulk_get_loan_status", `[{"clientId":8,"loanId":32}]`, http.MethodGet, "/loans/32"},
		{"bulk_disburse_loans", `[{"clientId":8,"loanId":32}]`, http.MethodPost, "/loans/32"},
		{"bulk_make_repayments", `[{"clientId":8,"loanId":32,"transactionAmount":100}]`, http.MethodPost, "/loans/32/transactions"},
		{"bulk_apply_fees", `[{"clientId":8,"loanId":32,"chargeId":3,"amount":10}]`, http.MethodPost, "/loans/32/charges"},
	}

	for _, tc := range tests {
		t.Run(tc.tool, func(t *testing.T) {
			var calls atomic.Int32
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				if r.Method != tc.method || r.URL.Path != tc.path {
					t.Errorf("received %s %s, want %s %s", r.Method, r.URL.Path, tc.method, tc.path)
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := w.Write([]byte(`{"resourceId":1}`)); err != nil {
					t.Errorf("write fake Fineract response: %v", err)
				}
			}))
			defer bank.Close()

			result := callBulkTool(t, bank, tc.tool, tc.requests)
			if result.IsError || calls.Load() != 1 {
				t.Errorf("sent %d requests, MCP result = %+v", calls.Load(), result)
			}
		})
	}
}

// Savings account 8 belongs to another client, so a client ID alone must not be read as the account.
func TestBulkSavingsBalanceSendsNothingWithOnlyTheClientID(t *testing.T) {
	var calls atomic.Int32
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		t.Errorf("received %s %s, want no request", r.Method, r.URL.RequestURI())
		w.Header().Set("Content-Type", "application/json")
		if _, err := w.Write([]byte(`{"id":8}`)); err != nil {
			t.Errorf("write fake Fineract response: %v", err)
		}
	}))
	defer bank.Close()

	result := callBulkTool(t, bank, "bulk_get_savings_balances", `[{"clientId":8}]`)
	if !result.IsError || calls.Load() != 0 {
		t.Errorf("sent %d requests, MCP result = %+v", calls.Load(), result)
	}
}
