//! Discovery reports exactly the capabilities advertised by the API.
use super::*;

#[test]
fn discovery_uses_the_registry_identifier_contract() -> Result<()> {
    let id = "ft:gpt-4o-mini:org:label:example";
    assert_eq!(
        catalog(&json!({"models":[{"id":id}]}))?.pointer("/0/id"),
        Some(&json!(id))
    );
    for invalid in ["/model", "org/../model", "org/./model", "model/"] {
        assert!(catalog(&json!({"data":[{"id":invalid}]})).is_err());
    }
    Ok(())
}

#[test]
fn discovery_never_guesses_or_forwards_metadata() -> Result<()> {
    let source = json!({"data":[
        {"id":"example/embedding-v1","internal":"private"},
        {"id":"another","capabilities":{"chat_completion":true,"embedding":false},"max_context_length":1024},
        {"id":"other","capabilities":["vision","vision","bad value"]}
    ]});
    assert_eq!(
        catalog(&source)?,
        json!([
            {"id":"example/embedding-v1","context":null,"capabilities":[]},
            {"id":"another","context":1024,"capabilities":["chat_completion"]},
            {"id":"other","context":null,"capabilities":["vision"]}
        ])
    );
    assert!(
        catalog(&json!({"models":[{"id":"https://host.example"}]})).is_err()
    );
    let candidates = vec![json!({"name":"model"}); 120];
    assert_eq!(
        catalog(&json!({"models":candidates}))?
            .as_array()
            .map(Vec::len),
        Some(100)
    );
    Ok(())
}
