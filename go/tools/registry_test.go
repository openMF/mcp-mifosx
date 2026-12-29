// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools

import (
	"bytes"
	"io"
	"net/http"
	"strings"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/mark3labs/mcp-go/server"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) {
	return f(r)
}

func newTestRegistryClient(t *testing.T, defs []BaseToolDef) (*client.Client, *int) {
	t.Helper()
	requestCount := 0
	httpClient := &http.Client{
		Transport: roundTripFunc(func(r *http.Request) (*http.Response, error) {
			requestCount++
			headers := make(http.Header)
			headers.Set("Content-Type", "application/json")
			return &http.Response{
				StatusCode: http.StatusOK,
				Header:     headers,
				Body:       io.NopCloser(bytes.NewBufferString(`{"resourceId": 1}`)),
			}, nil
		}),
	}

	mcpSrv := server.NewMCPServer("test-registry", "1.0.0")
	reg := &Registry{
		Server:   mcpSrv,
		Fineract: &adapter.FineractClient{BaseURL: "https://fineract.invalid", HTTP: httpClient},
	}
	reg.registerTools(defs)

	local, err := client.NewInProcessClient(mcpSrv)
	if err != nil {
		t.Fatalf("new in-process client: %v", err)
	}
	t.Cleanup(func() {
		if err := local.Close(); err != nil {
			t.Errorf("close MCP client: %v", err)
		}
	})

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "registry-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatalf("initialize client: %v", err)
	}

	return local, &requestCount
}

func resultText(res *mcp.CallToolResult) string {
	var parts []string
	for _, c := range res.Content {
		if tc, ok := c.(mcp.TextContent); ok {
			parts = append(parts, tc.Text)
		}
	}
	return strings.Join(parts, "\n")
}

func TestRegisterTools_RequiredParamValidation(t *testing.T) {
	defs := []BaseToolDef{
		{
			Name:        "test_close_client",
			Description: "Test tool with required and optional params",
			Method:      http.MethodPost,
			EndpointURL: "clients/%v?command=close",
			Params: []ToolParam{
				{Name: "clientId", Type: "number", Required: true, IsPathVar: true},
				{Name: "closureReasonId", Type: "number", Required: true, IsBodyVar: true},
				{Name: "note", Type: "string", Required: false, IsBodyVar: true},
				{Name: "transactionDate", Type: "string", Required: true, IsBodyVar: true},
				{Name: "dateFormat", Type: "string", Required: true, IsBodyVar: true},
				{Name: "locale", Type: "string", Required: true, IsBodyVar: true},
			},
		},
	}

	tests := []struct {
		name      string
		args      map[string]any
		wantErr   bool
		wantSub   string
		wantCalls int
	}{
		{
			name:      "missing required parameter rejects before HTTP call",
			args:      map[string]any{"clientId": 5},
			wantErr:   true,
			wantSub:   "Missing required parameter: closureReasonId",
			wantCalls: 0,
		},
		{
			name:      "nil required parameter rejects before HTTP call",
			args:      map[string]any{"clientId": 5, "closureReasonId": nil},
			wantErr:   true,
			wantSub:   "Missing required parameter: closureReasonId",
			wantCalls: 0,
		},
		{
			name:      "blank string required parameter rejects before HTTP call",
			args:      map[string]any{"clientId": 5, "closureReasonId": "   "},
			wantErr:   true,
			wantSub:   "Missing required parameter: closureReasonId",
			wantCalls: 0,
		},
		{
			name:      "all required present and defaulted fields omitted succeeds",
			args:      map[string]any{"clientId": 5, "closureReasonId": 41},
			wantErr:   false,
			wantCalls: 1,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			local, calls := newTestRegistryClient(t, defs)
			res, err := local.CallTool(t.Context(), mcp.CallToolRequest{
				Params: mcp.CallToolParams{Name: "test_close_client", Arguments: tc.args},
			})
			if err != nil {
				t.Fatalf("CallTool error: %v", err)
			}
			if *calls != tc.wantCalls {
				t.Fatalf("HTTP call count = %d, want %d", *calls, tc.wantCalls)
			}
			if res.IsError != tc.wantErr {
				t.Fatalf("IsError = %v, want %v (text: %s)", res.IsError, tc.wantErr, resultText(res))
			}
			if tc.wantSub != "" && !strings.Contains(resultText(res), tc.wantSub) {
				t.Fatalf("result text = %q, want substring %q", resultText(res), tc.wantSub)
			}
		})
	}
}
