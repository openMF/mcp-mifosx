// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// Fineract rejects a new group or center without the active flag, and an active one
// without an activation date, so both have to reach the request body.
func TestCreateGroupAndCenterSendTheActiveFlag(t *testing.T) {
	for _, tc := range []struct {
		name, tool, path string
		args, want       map[string]any
	}{
		{
			"pending group", "create_group", "/groups",
			map[string]any{"name": "Alpha", "officeId": 1, "active": false},
			map[string]any{"name": "Alpha", "officeId": 1.0, "active": false},
		},
		{
			"active group", "create_group", "/groups",
			map[string]any{"name": "Alpha", "officeId": 1, "active": true, "activationDate": "2026-12-15"},
			map[string]any{"name": "Alpha", "officeId": 1.0, "active": true, "activationDate": "2026-12-15", "dateFormat": "yyyy-MM-dd", "locale": "en"},
		},
		{
			"pending center", "create_center", "/centers",
			map[string]any{"name": "North", "officeId": 1, "active": false},
			map[string]any{"name": "North", "officeId": 1.0, "active": false},
		},
		{
			"active center", "create_center", "/centers",
			map[string]any{"name": "North", "officeId": 1, "active": true, "activationDate": "2026-12-15"},
			map[string]any{"name": "North", "officeId": 1.0, "active": true, "activationDate": "2026-12-15", "dateFormat": "yyyy-MM-dd", "locale": "en"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls atomic.Int32
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				if r.Method != http.MethodPost || r.URL.Path != tc.path {
					t.Errorf("unexpected request: %s %s", r.Method, r.URL.Path)
				}
				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Errorf("decode request body: %v", err)
				}
				if !reflect.DeepEqual(body, tc.want) {
					t.Errorf("sent %v, want %v", body, tc.want)
				}
				if _, err := w.Write([]byte(`{"resourceId":5}`)); err != nil {
					t.Errorf("write response: %v", err)
				}
			}))
			defer bank.Close()

			srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
			local, err := client.NewInProcessClient(srv.MCPServer)
			if err != nil {
				t.Fatalf("create MCP client: %v", err)
			}
			defer func() {
				if err := local.Close(); err != nil {
					t.Errorf("close MCP client: %v", err)
				}
			}()

			var init mcp.InitializeRequest
			init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
			init.Params.ClientInfo = mcp.Implementation{Name: "group-center-create-test", Version: "1"}
			if _, err := local.Initialize(t.Context(), init); err != nil {
				t.Fatalf("initialize MCP client: %v", err)
			}

			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{Name: tc.tool, Arguments: tc.args}})
			if err != nil {
				t.Fatalf("call %s: %v", tc.tool, err)
			}
			if result.IsError {
				t.Errorf("unexpected MCP result: %+v", result)
			}
			if calls.Load() != 1 {
				t.Errorf("sent %d requests, want 1", calls.Load())
			}
		})
	}
}

// A bad active flag or activation date is refused before anything is sent to Fineract.
func TestCreateGroupAndCenterRejectInvalidActivation(t *testing.T) {
	var calls atomic.Int32
	bank := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		calls.Add(1)
	}))
	defer bank.Close()

	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(fmt.Errorf("create MCP client: %w", err))
	}
	defer func() {
		if err := local.Close(); err != nil {
			t.Error(fmt.Errorf("close MCP client: %w", err))
		}
	}()

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "group-center-reject-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(fmt.Errorf("initialize MCP client: %w", err))
	}

	const badFlag = "active must be true or false"
	const badDate = "activationDate must be a yyyy-MM-dd date"
	for _, tool := range []string{"create_group", "create_center"} {
		for _, tc := range []struct {
			name   string
			fields map[string]any
			want   string
		}{
			{"missing active", map[string]any{}, badFlag},
			{"text active", map[string]any{"active": "false"}, badFlag},
			{"null active", map[string]any{"active": nil}, badFlag},
			{"active without a date", map[string]any{"active": true}, "activationDate is required when active is true"},
			{"active with a null date", map[string]any{"active": true, "activationDate": nil}, "activationDate is required when active is true"},
			{"empty date", map[string]any{"active": true, "activationDate": ""}, badDate},
			{"other date format", map[string]any{"active": true, "activationDate": "15/12/2026"}, badDate},
			{"impossible date", map[string]any{"active": true, "activationDate": "2026-02-30"}, badDate},
			{"numeric date", map[string]any{"active": true, "activationDate": 20261215}, badDate},
			{"pending with a bad date", map[string]any{"active": false, "activationDate": "soon"}, badDate},
		} {
			t.Run(tool+"/"+tc.name, func(t *testing.T) {
				args := map[string]any{"name": "Alpha", "officeId": 1}
				maps.Copy(args, tc.fields)
				before := calls.Load()

				result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{Name: tool, Arguments: args}})
				if err != nil {
					t.Fatal(fmt.Errorf("call %s: %w", tool, err))
				}
				if !result.IsError || len(result.Content) != 1 {
					t.Fatalf("got %+v, want an error", result)
				}
				message, ok := result.Content[0].(mcp.TextContent)
				if !ok || !strings.Contains(message.Text, tc.want) {
					t.Errorf("got %+v, want %q", result.Content[0], tc.want)
				}
				if sent := calls.Load() - before; sent != 0 {
					t.Errorf("sent %d requests, want none", sent)
				}
			})
		}
	}
}
