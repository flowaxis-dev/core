def handle(event, context):
    name = event["name"].strip()
    if not name:
        raise ValueError("missing name")
    return {"message": "Hello " + name}
