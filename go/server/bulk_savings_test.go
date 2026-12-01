// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"maps"
	"net/http"
	"net/http/httptest"
	"reflect"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

func TestBulkPostRoutesOwnerAndPathIdentifiers(t *testing.T) {
	tests := []struct {
		name, tool, endpoint string
		fields               map[string]any
		idField              string
		id                   float64
		idInBody             bool
	}{
		{
			name: "individual savings application", tool: "bulk_create_savings_accounts",
			endpoint: "/savingsaccounts", idField: "clientId", id: 41, idInBody: true,
			fields: map[string]any{"productId": float64(2), "submittedOnDate": "2026-11-30", "dateFormat": "yyyy-MM-dd", "locale": "en"},
		},
		{
			name: "group savings application", tool: "bulk_create_savings_accounts",
			endpoint: "/savingsaccounts", idField: "groupId", id: 42, idInBody: true,
			fields: map[string]any{"productId": float64(2), "submittedOnDate": "2026-11-30", "dateFormat": "yyyy-MM-dd", "locale": "en"},
		},
		{
			name: "activation of an existing client", tool: "bulk_activate_clients",
			endpoint: "/clients/41?command=activate", idField: "clientId", id: 41,
			fields: map[string]any{"activationDate": "2026-11-30", "dateFormat": "yyyy-MM-dd", "locale": "en"},
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			item := maps.Clone(tc.fields)
			item[tc.idField] = tc.id
			requests, err := json.Marshal([]map[string]any{item})
			if err != nil {
				t.Fatal(err)
			}
			expectedBody := tc.fields
			if tc.idInBody {
				expectedBody = item
			}

			var calls atomic.Int32
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				if r.Method != http.MethodPost || r.URL.RequestURI() != tc.endpoint {
					t.Errorf("received %s %s, want POST %s", r.Method, r.URL.RequestURI(), tc.endpoint)
				}
				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Errorf("could not decode Fineract request: %v", err)
					w.WriteHeader(http.StatusBadRequest)
					return
				}
				if !reflect.DeepEqual(body, expectedBody) {
					t.Errorf("Fineract request body = %v, want %v", body, expectedBody)
					w.WriteHeader(http.StatusBadRequest)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				_, _ = w.Write([]byte(`{"resourceId":123}`))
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
			init.Params.ClientInfo = mcp.Implementation{Name: "bulk-savings-test", Version: "1"}
			if _, err := local.Initialize(t.Context(), init); err != nil {
				t.Fatal(err)
			}
			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
				Name: tc.tool, Arguments: map[string]any{"requests": string(requests)},
			}})
			if err != nil {
				t.Fatal(err)
			}
			if result.IsError || calls.Load() != 1 {
				t.Errorf("sent %d requests, MCP result = %+v", calls.Load(), result)
			}
		})
	}
}
