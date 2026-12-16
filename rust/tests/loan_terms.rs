// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.

//! A new loan is priced by its product. These tests run the loan tools against a local stand-in
//! for Fineract and look at what they send.

use axum::{body::Bytes, http::{Method, Uri}, Json, Router};
use mcp_rust_mifosx::{adapter::FineractAdapter, domains::loans::*};
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};

type Requests = Arc<Mutex<Vec<(String, String, Value)>>>;

/// Product 4 has 1% per month with flat interest; product 9 has no rate at all.
fn answer(method: &Method, uri: &Uri) -> Value {
    let query = uri.query().unwrap_or_default();
    match (method.as_str(), uri.path()) {
        ("GET", "/loanproducts") => json!([{"id": 4, "name": "Classic Monthly"}]),
        ("GET", "/loans/template") if query.ends_with("productId=9") => json!({"interestType": {"id": 0}}),
        ("GET", "/loans/template") => json!({
            "interestRatePerPeriod": 1.0, "interestType": {"id": 1}, "amortizationType": {"id": 1},
            "interestCalculationPeriodType": {"id": 0}, "transactionProcessingStrategyCode": "creocore-strategy"
        }),
        ("GET", "/loans/7") => json!({
            "clientId": 3, "loanProductId": 2, "principal": 900.0, "numberOfRepayments": 6,
            "termFrequency": 6, "interestRatePerPeriod": 12.5, "interestType": {"id": 0}, "amortizationType": {"id": 1},
            "interestCalculationPeriodType": {"id": 1}, "transactionProcessingStrategyCode": "mifos-standard-strategy"
        }),
        _ => json!({"resourceId": 1}),
    }
}

/// An adapter that talks to the stand-in, and the requests it has received.
async fn fineract() -> (FineractAdapter, Requests) {
    let requests = Requests::default();
    let log = requests.clone();
    let app = Router::new().fallback(move |method: Method, uri: Uri, body: Bytes| {
        let log = log.clone();
        async move {
            let sent = serde_json::from_slice(&body).unwrap_or(Value::Null);
            log.lock().unwrap().push((method.to_string(), uri.to_string(), sent));
            Json(answer(&method, &uri))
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
    (FineractAdapter::new().unwrap(), requests)
}

fn written(requests: &Requests) -> Vec<(String, String, Value)> {
    requests.lock().unwrap().iter().filter(|(method, _, _)| method != "GET").cloned().collect()
}

fn assert_terms_of_product_4(loan: &Value) {
    assert_eq!(loan["productId"], 4);
    assert_eq!(loan["interestRatePerPeriod"], 1.0);
    assert_eq!(loan["interestType"], 1);
    assert_eq!(loan["amortizationType"], 1);
    assert_eq!(loan["interestCalculationPeriodType"], 0);
    assert_eq!(loan["transactionProcessingStrategyCode"], "creocore-strategy");
}

#[tokio::test]
async fn a_new_loan_gets_the_terms_of_its_product() {
    let (adapter, requests) = fineract().await;

    let loan = CreateLoanReq { client_id: 3, amount_exactly_from_user_prompt: 1000.5, months: 6, product_id: Some(4) };
    create_loan(&adapter, loan).await.unwrap();

    assert_eq!(requests.lock().unwrap()[0].1, "/loans/template?templateType=individual&clientId=3&productId=4");
    let sent = written(&requests);
    assert_eq!(sent.len(), 1);
    assert_terms_of_product_4(&sent[0].2);
    assert_eq!(sent[0].2["clientId"], 3);
    assert_eq!(sent[0].2["principal"], "1000.5");
    assert_eq!(sent[0].2["numberOfRepayments"], 6);
    assert_eq!(sent[0].2["loanType"], "individual");
}

#[tokio::test]
async fn a_group_loan_gets_the_terms_of_its_product() {
    let (adapter, requests) = fineract().await;

    let loan = CreateGroupLoanReq { group_id: 5, amount_exactly_from_user_prompt: 1000.0, months: 6, product_id: Some(4) };
    create_group_loan(&adapter, loan).await.unwrap();

    assert_eq!(requests.lock().unwrap()[0].1, "/loans/template?templateType=group&groupId=5&productId=4");
    let sent = written(&requests);
    assert_terms_of_product_4(&sent[0].2);
    assert_eq!(sent[0].2["groupId"], 5);
    assert_eq!(sent[0].2["loanType"], "group");
}

#[tokio::test]
async fn a_loan_moved_to_another_product_gets_the_terms_of_that_product() {
    let (adapter, requests) = fineract().await;

    let change = UpdateLoanReq { loan_id: 7, amount_exactly_from_user_prompt: None, months: None, product_id: Some(4) };
    update_loan(&adapter, change).await.unwrap();

    assert_terms_of_product_4(&written(&requests)[0].2);
}

/// Product 1 used to be the fallback, so a move to it was taken for no move at all.
#[tokio::test]
async fn a_loan_moved_to_product_1_gets_the_terms_of_product_1() {
    let (adapter, requests) = fineract().await;

    let change = UpdateLoanReq { loan_id: 7, amount_exactly_from_user_prompt: None, months: None, product_id: Some(1) };
    update_loan(&adapter, change).await.unwrap();

    let sent = written(&requests);
    assert_eq!(sent[0].2["productId"], 1);
    assert_eq!(sent[0].2["interestRatePerPeriod"], 1.0);
}

#[tokio::test]
async fn a_loan_that_keeps_its_product_keeps_its_terms() {
    let (adapter, requests) = fineract().await;

    let change = UpdateLoanReq { loan_id: 7, amount_exactly_from_user_prompt: Some(1200.0), months: None, product_id: None };
    update_loan(&adapter, change).await.unwrap();

    let sent = written(&requests);
    assert_eq!(sent[0].2["productId"], 2);
    assert_eq!(sent[0].2["interestRatePerPeriod"], 12.5);
    assert_eq!(sent[0].2["principal"], "1200");
}

#[tokio::test]
async fn nothing_is_created_without_a_product_or_without_its_rate() {
    let (adapter, requests) = fineract().await;
    let loan = |product_id| CreateLoanReq { client_id: 3, amount_exactly_from_user_prompt: 1000.0, months: 6, product_id };

    let no_product = create_loan(&adapter, loan(None)).await.unwrap_err();
    assert!(no_product.message.ends_with("Classic Monthly (ID: 4)"), "{}", no_product.message);
    let no_rate = create_loan(&adapter, loan(Some(9))).await.unwrap_err();
    assert!(no_rate.message.contains("interestRatePerPeriod"), "{}", no_rate.message);

    assert!(written(&requests).is_empty());
}
