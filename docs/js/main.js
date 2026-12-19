// NBA Scraper site — nav toggle, scrollspy, screenshot lightbox

const navLinks = document.getElementById('navLinks');
const navToggle = document.getElementById('navToggle');

navToggle.addEventListener('click', () => navLinks.classList.toggle('open'));
navLinks.querySelectorAll('a').forEach(a =>
  a.addEventListener('click', () => navLinks.classList.remove('open'))
);

// Scrollspy — highlight the nav link for the current section
const sections = ['features', 'views', 'parlays', 'docs'];
const spyLinks = document.querySelectorAll('.nav-links a');
window.addEventListener('scroll', () => {
  let current = '';
  for (const id of sections) {
    const el = document.getElementById(id);
    if (el && el.getBoundingClientRect().top <= 120) current = id;
  }
  spyLinks.forEach(a =>
    a.classList.toggle('active', a.getAttribute('href') === '#' + current)
  );
}, { passive: true });

// Screenshot lightbox
const lightbox = document.getElementById('lightbox');
const lightboxImg = document.getElementById('lightboxImg');
const lightboxCap = document.getElementById('lightboxCap');

document.querySelectorAll('.view-card').forEach(card => {
  card.addEventListener('click', () => {
    const full = card.dataset.full;
    const title = card.querySelector('h3').textContent;
    lightboxImg.src = full;
    lightboxCap.textContent = title;
    lightbox.classList.add('open');
    document.body.style.overflow = 'hidden';
  });
});

function closeLightbox() {
  lightbox.classList.remove('open');
  lightboxImg.src = '';
  document.body.style.overflow = '';
}
lightbox.addEventListener('click', closeLightbox);
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeLightbox();
});
