// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools_test

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
	"github.com/openMF/mcp-mifosx/go/server"
)

func TestApprovalToolsReportOnlyTheApprovalRequests(t *testing.T) {
	loanArgs := map[string]any{
		"loanId": 41, "approvedOnDate": "2026-11-30", "dateFormat": "yyyy-MM-dd", "locale": "en",
	}
	twoSavings := map[string]any{"requests": `[
		{"savingsId":41,"approvedOnDate":"2026-11-30","dateFormat":"yyyy-MM-dd","locale":"en"},
		{"savingsId":42,"approvedOnDate":"2026-11-30","dateFormat":"yyyy-MM-dd","locale":"en"}
	]`}
	savingsPaths := []string{"/savingsaccounts/41?command=approve", "/savingsaccounts/42?command=approve"}
	tests := []struct {
		name     string
		tool     string
		args     map[string]any
		paths    []string
		legacy   bool
		reject   []string
		wantText []string
	}{
		{
			name: "loan approval", tool: "approve_loan", args: loanArgs,
			paths:    []string{"/loans/41?command=approve"},
			wantText: []string{"loan approval request", "Disbursement is separate", `"resourceId":41`},
		},
		{
			name: "legacy loan approval", tool: "approve_and_disburse_loan", args: loanArgs, legacy: true,
			paths:    []string{"/loans/41?command=approve"},
			wantText: []string{"loan approval request", "Disbursement is separate", `"resourceId":41`},
		},
		{
			name: "loan approval rejected", tool: "approve_loan", args: loanArgs,
			paths: []string{"/loans/41?command=approve"}, reject: []string{"/loans/41"},
			wantText: []string{"API Error 400"},
		},
		{
			name: "bulk savings approvals", tool: "bulk_approve_savings", args: twoSavings,
			paths:    savingsPaths,
			wantText: []string{"savings approval requests", "Activation is separate", `"resourceId":41`, `"resourceId":42`},
		},
		{
			name: "legacy bulk savings approvals", tool: "bulk_approve_and_activate_savings", args: twoSavings, legacy: true,
			paths:    savingsPaths,
			wantText: []string{"savings approval requests", "Activation is separate", `"resourceId":41`, `"resourceId":42`},
		},
		{
			name: "one bulk approval rejected", tool: "bulk_approve_savings", args: twoSavings,
			paths: savingsPaths, reject: []string{"/savingsaccounts/42"},
			wantText: []string{"savings approval requests", "Activation is separate", `"resourceId":41`, "Error on index 1: API Error 400"},
		},
		{
			name: "both bulk approvals rejected", tool: "bulk_approve_and_activate_savings", args: twoSavings, legacy: true,
			paths: savingsPaths, reject: []string{"/savingsaccounts/41", "/savingsaccounts/42"},
			wantText: []string{"savings approval requests", "Activation is separate", "Error on index 0: API Error 400", "Error on index 1: API Error 400"},
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			var mu sync.Mutex
			var requests []string
			fineract := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				mu.Lock()
				requests = append(requests, req.URL.RequestURI())
				mu.Unlock()
				if req.Method != http.MethodPost {
					t.Errorf("expected POST, got %s", req.Method)
				}
				var body map[string]any
				if err := json.NewDecoder(req.Body).Decode(&body); err != nil {
					t.Errorf("decode request: %v", err)
				}
				if len(body) != 3 || body["approvedOnDate"] != "2026-11-30" ||
					body["dateFormat"] != "yyyy-MM-dd" || body["locale"] != "en" {
					t.Errorf("unexpected approval payload: %v", body)
				}
				w.Header().Set("Content-Type", "application/json")
				if slices.Contains(tc.reject, req.URL.Path) {
					w.WriteHeader(http.StatusBadRequest)
					fmt.Fprint(w, `{"developerMessage":"Approval rejected"}`)
					return
				}
				_, id, _ := strings.Cut(req.URL.Path[1:], "/")
				fmt.Fprintf(w, `{"resourceId":%s}`, id)
			}))
			defer fineract.Close()

			srv := server.NewMifosMcpServer(&adapter.FineractClient{BaseURL: fineract.URL, HTTP: fineract.Client()})
			mcpClient, err := client.NewInProcessClient(srv.MCPServer)
			if err != nil {
				t.Fatal(err)
			}
			defer mcpClient.Close()

			var init mcp.InitializeRequest
			init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
			init.Params.ClientInfo = mcp.Implementation{Name: "approval-test", Version: "1"}
			if _, err := mcpClient.Initialize(t.Context(), init); err != nil {
				t.Fatal(err)
			}
			catalog, err := mcpClient.ListTools(t.Context(), mcp.ListToolsRequest{})
			if err != nil {
				t.Fatal(err)
			}
			index := slices.IndexFunc(catalog.Tools, func(tool mcp.Tool) bool { return tool.Name == tc.tool })
			if index < 0 {
				t.Fatalf("%s is missing from the local catalog", tc.tool)
			}
			description := strings.ToLower(catalog.Tools[index].Description)
			if !strings.Contains(description, "only") || strings.Contains(description, "deprecated") != tc.legacy {
				t.Errorf("unexpected tool description: %q", description)
			}

			var request mcp.CallToolRequest
			request.Params.Name, request.Params.Arguments = tc.tool, tc.args
			result, err := mcpClient.CallTool(t.Context(), request)
			if err != nil {
				t.Fatal(err)
			}
			if len(result.Content) != 1 {
				t.Fatalf("expected one result item, got %v", result.Content)
			}
			text, ok := result.Content[0].(mcp.TextContent)
			if !ok {
				t.Fatalf("expected a text result, got %v", result.Content)
			}
			wantError := len(tc.reject) > 0
			if result.IsError != wantError || strings.HasPrefix(text.Text, "SUCCESS:") == wantError {
				t.Errorf("unexpected MCP result: isError=%t, text=%q", result.IsError, text.Text)
			}
			for _, part := range tc.wantText {
				if !strings.Contains(text.Text, part) {
					t.Errorf("response %q is missing %q", text.Text, part)
				}
			}
			mu.Lock()
			defer mu.Unlock()
			slices.Sort(requests)
			if !slices.Equal(requests, tc.paths) {
				t.Errorf("sent %v, want %v", requests, tc.paths)
			}
		})
	}
}
