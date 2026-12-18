// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.

//! Tools that read something about a client, run against a local stand-in for Fineract.

use axum::{http::{StatusCode, Uri}, Json, Router};
use mcp_rust_mifosx::{adapter::FineractAdapter, domains::{clients, loans}};
use rmcp::{model::CallToolResult, ErrorData};
use serde_json::{json, Value};
use std::sync::Mutex;

/// Client 3 has loans in every state. Client 4 gets an answer that is not a list of loans.
fn answer(uri: &Uri) -> Option<Value> {
    let loan = |id: i64, status: &str, in_arrears: bool, summary: Value| json!({
        "id": id, "accountNo": format!("00000000{id}"), "loanProductName": "Small Loan", "inArrears": in_arrears,
        "status": {"value": status}, "summary": summary
    });
    let summary = |overdue: f64| json!({"totalOverdue": overdue, "principalOutstanding": 900.0, "currency": {"code": "USD"}});
    match (uri.path(), uri.query().unwrap_or_default()) {
        ("/client/3/addresses", _) => Some(json!([{"city": "Nairobi"}])),
        ("/loans", query) if query.contains("clientId=3") => Some(json!({"totalFilteredRecords": 4, "pageItems": [
            loan(1, "Active", true, summary(125.5)),
            loan(2, "Active", false, summary(0.0)),
            loan(3, "Submitted and pending approval", false, Value::Null),
            loan(4, "Active", false, summary(40.0)),
        ]})),
        ("/loans", _) => Some(json!({"response": "maintenance"})),
        _ => None,
    }
}

async fn fineract() -> FineractAdapter {
    let app = Router::new().fallback(|uri: Uri| async move {
        match answer(&uri) {
            Some(body) => (StatusCode::OK, Json(body)),
            None => (StatusCode::NOT_FOUND, Json(json!({"error": "Not Found"}))),
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

    // The adapter takes its address from the environment, which all tests of this file share.
    static ENVIRONMENT: Mutex<()> = Mutex::new(());
    let _one_at_a_time = ENVIRONMENT.lock().unwrap();
    std::env::set_var("MIFOSX_BASE_URL", format!("http://{address}"));
    std::env::set_var("MIFOSX_USERNAME", "mifos");
    std::env::set_var("MIFOSX_PASSWORD", "password");
    FineractAdapter::new().unwrap()
}

fn content(result: Result<CallToolResult, ErrorData>) -> Value {
    let result = serde_json::to_value(result.unwrap()).unwrap();
    serde_json::from_str(result["content"][0]["text"].as_str().unwrap()).unwrap()
}

#[tokio::test]
async fn overdue_loans_are_only_the_ones_with_something_overdue() {
    let found = content(loans::get_overdue_loans(&fineract().await, loans::ClientIdReq { client_id: 3 }).await);

    assert_eq!(found["count"], 2);
    let ids: Vec<&Value> = found["overdueLoans"].as_array().unwrap().iter().map(|loan| &loan["loanId"]).collect();
    assert_eq!(ids, [1, 4]);
    assert_eq!(found["overdueLoans"][0], json!({
        "loanId": 1, "accountNo": "000000001", "productName": "Small Loan", "status": "Active",
        "totalOverdue": 125.5, "principalOutstanding": 900.0, "currency": "USD"
    }));
}

#[tokio::test]
async fn an_answer_without_loans_is_not_reported_as_nothing_overdue() {
    let error = loans::get_overdue_loans(&fineract().await, loans::ClientIdReq { client_id: 4 }).await.unwrap_err();

    assert!(error.message.contains("no list of loans"), "{}", error.message);
}

#[tokio::test]
async fn the_addresses_of_a_client_are_found() {
    let found = content(clients::get_client_addresses(&fineract().await, clients::ClientIdReq { client_id: 3 }).await);

    assert_eq!(found[0]["city"], "Nairobi");
}
