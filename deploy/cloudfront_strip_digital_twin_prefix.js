function handler(event) {
  var req = event.request;
  var prefix = '/digital-twin';

  if (req.uri === prefix) {
    return {
      statusCode: 301,
      statusDescription: 'Moved Permanently',
      headers: {
        location: { value: prefix + '/app' }
      }
    };
  }

  if (req.uri === prefix + '/index.html') {
    req.uri = '/';
    return req;
  }

  if (req.uri.indexOf(prefix + '/') === 0) {
    req.uri = req.uri.substring(prefix.length);
    if (req.uri === '') {
      req.uri = '/';
    }
  }

  return req;
}
