// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// Fineract reads an amount in a JSON string with the request locale. For "de" the dot
// groups thousands, so "12.34" is saved as 1234. A JSON number is read the same in every locale.
func TestAmountIsSentAsNumberForAnyLocale(t *testing.T) {
	tests := []struct {
		tool   string
		field  string
		amount any
		want   string
		args   map[string]any
	}{
		{"apply_late_fee", "amount", 12.34, "12.34", map[string]any{"loanId": 32, "chargeId": 3, "dueDate": "2027-01-30"}},
		{"apply_savings_charge", "amount", 7.25, "7.25", map[string]any{"savingsId": 41, "chargeId": 9, "dueDate": "2027-01-15"}},
		{"deposit_savings", "transactionAmount", 100.5, "100.50", map[string]any{"savingsId": 41, "transactionDate": "2026-12-31"}},
		{"withdraw_savings", "transactionAmount", "1500", "1500.00", map[string]any{"savingsId": 41, "transactionDate": "2026-12-31"}},
		{"waive_interest", "transactionAmount", 3, "3.00", map[string]any{"loanId": 32, "transactionDate": "2026-12-31"}},
	}
	for _, tc := range tests {
		t.Run(tc.tool, func(t *testing.T) {
			var sent map[string]json.RawMessage
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				data, err := io.ReadAll(r.Body)
				if err != nil {
					t.Errorf("read request body: %v", err)
					w.WriteHeader(http.StatusInternalServerError)
					return
				}
				if err := json.Unmarshal(data, &sent); err != nil {
					t.Errorf("body is not a JSON object: %s", data)
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := w.Write([]byte(`{"resourceId":1}`)); err != nil {
					t.Errorf("write response: %v", err)
				}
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
			init.Params.ClientInfo = mcp.Implementation{Name: "amount-locale-test", Version: "1"}
			if _, err := local.Initialize(t.Context(), init); err != nil {
				t.Fatal(err)
			}

			args := map[string]any{tc.field: tc.amount, "dateFormat": "yyyy-MM-dd", "locale": "de"}
			for k, v := range tc.args {
				args[k] = v
			}
			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{Name: tc.tool, Arguments: args}})
			if err != nil {
				t.Fatal(err)
			}
			if result.IsError {
				t.Fatalf("unexpected MCP error: %+v", result)
			}
			if got := string(sent[tc.field]); got != tc.want {
				t.Errorf("%s sent as %s, want the JSON number %s", tc.field, got, tc.want)
			}
			if got := string(sent["locale"]); got != `"de"` {
				t.Errorf("locale sent as %s, want \"de\"", got)
			}
		})
	}
}
