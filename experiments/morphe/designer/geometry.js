const Geometry = (() => {
  function buttons(l) {
    const width = Math.floor((l.width - 2*l.button_side_padding - l.button_spacing)/2);
    return {width, x:(width + l.button_spacing)/2, y:-l.height/2 + l.button_padding + l.button_height/2};
  }

  function space(l) {
    const top = l.height/2 - l.header_padding - l.header_height - l.padding_top;
    const bottom = buttons(l).y + l.button_height/2 + l.padding_bottom;
    return {top, bottom, center:(top + bottom)/2, available:top - bottom};
  }

  function rows(l, template) {
    const sizes = {T:l.text_height, F:l.field_height, H:l.digest_height, S:l.toggle_size, L:l.toggle_size};
    const total = [...template].reduce((n,k) => n + sizes[k], 0) + (template.length - 1)*l.spacing;
    let cursor = space(l).center + total/2;
    return [...template].map(kind => {
      const height = sizes[kind], y = cursor - height/2;
      cursor -= height + l.spacing;
      return {kind, height, y};
    });
  }

  function issues(l) {
    const messages = [];
    if (buttons(l).width <= 12) messages.push("Нет места для кнопок");
    if (l.field_width > l.width || l.digest_width > l.width) messages.push("Поле шире окна");
    if (4*l.digest_step > l.digest_height) messages.push("Строки SHA-256 выходят за рамку");
    const cases = {TFS:"Сервер", TFT:"Доверие / код", TFFT:"Смена доверия", TFFL:"Вход", TTT:"Аккаунт", H:"SHA-256"};
    for (const [t, name] of Object.entries(cases)) {
      const first = rows(l,t)[0], delta = 2*(first.y + first.height/2 - space(l).top);
      if (delta > 0) messages.push(name + " · не хватает " + delta + " ед.");
    }
    return messages;
  }
  return {buttons, space, rows, issues};
})();
if (typeof module !== "undefined") module.exports = Geometry;
