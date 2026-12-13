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

func TestDepositRejectsInvalidTransactionAmount(t *testing.T) {
	var calls atomic.Int32
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		t.Errorf("invalid amount reached Fineract: %s %s", r.Method, r.URL.RequestURI())
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(`{"resourceId":1}`))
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
	init.Params.ClientInfo = mcp.Implementation{Name: "amount-format-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}

	cases := []struct {
		name   string
		amount any
	}{
		{"non_numeric_string", "not-a-number"},
		{"boolean", true},
		{"nan_string", "NaN"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			before := calls.Load()
			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
				Name: "deposit_savings",
				Arguments: map[string]any{
					"savingsId":         41,
					"transactionAmount": tc.amount,
					"transactionDate":   "2026-01-15",
					"dateFormat":        "yyyy-MM-dd",
					"locale":            "en",
				},
			}})
			if err != nil {
				t.Fatal(err)
			}
			if !result.IsError {
				t.Fatalf("expected MCP tool error for amount %v, got %+v", tc.amount, result)
			}
			if calls.Load() != before {
				t.Fatalf("invalid amount %v dispatched %d Fineract requests", tc.amount, calls.Load()-before)
			}
			if len(result.Content) == 0 {
				t.Fatal("missing error content")
			}
			message, ok := result.Content[0].(mcp.TextContent)
			if !ok || message.Text == "" {
				t.Fatalf("unexpected MCP error content: %+v", result.Content[0])
			}
		})
	}
}
